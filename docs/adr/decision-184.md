# Separate ownership of archive effects from durable scheduling

- Decision identity: 184.
- Date: 2026-11-28.
- Status: Accepted design for the single-host database authority. The
  implemented command services and provider still run under global exclusion.

## Context

The original flock protects more than the destination reference. A Sync
can reconcile other journals before download, write a transaction from a
producer, prune after hashing, and regenerate metadata for the entire
archive. A revision-specific Verify merges a target-wide catalog. The
provider also participates in the global database slot and owns the
registered mount. Different SHAs and different export paths alone cannot
establish independence. See the [archive effect inventory](../archive-ownership.md).

## Ownership and order

The selected controller remains the only SQL writer. A short transaction
admits immutable intent and reserves attempt, worker and capacity budgets.
It commits before waiting on a worker, host lock, network, or filesystem.
Workers receive no SQL connection. A callback must authenticate controller
epoch, job/item, attempt, peer and sequence before SQL can advance. Terminal
or replaced attempts cannot submit new effects. Loss of acknowledgement
leaves the original claim held until fenced and reconciled.

The single host must exclude legacy writers for the entire scoped execution
period by retaining the enrolled original archive flock. One effective
executor owner controls each target, including publication and validation
of its physical binding. Child transfer/hash work borrows only the exact
attempt, target and repository capabilities it needs. It cannot release the
owner's descriptors, publish, or dispatch maintenance. Separate credentials
and the verifier's isolated execution profile continue to apply.

The current serial worker first owns the original role companion flock and
reports its device/inode under the authenticated attempt before entering
the service's archive lock. Keep that companion, peer identity and heartbeat
bound to the attempt through joined effects and the acknowledged outcome.
A protected transition must account for both flock identities.

The serial implementation binds the pending frame, sequence and progress to
one attempt. It seals domain callbacks after joining the producer and retains
the companion through outcome or drain acknowledgement. Sync grants each
download the original target check and preparation rights for one resolved
SHA and transaction. Synchronous ingestion and verification hashing retain
read and measurement rights. The serial target owner holds the common flock
and handles publication, reports, maintenance and catalog updates.

Acquire the following effect guards left to right. The first is a logical
admission barrier inside the owner of the original flock. It is never a
shared acquisition of the original exclusive flock. Each target barrier is
inside its single target owner. Resolve keys from frozen validated identity:
target and archive UUID, then repository type and normalized ID. Within a
rank acquire multiple keys in canonical sorted order. Release in reverse.
Never upgrade a shared hold in place. From transfer through commit retain
the repository and shared target grants, adding the innermost commit grant
only when the owner needs it. A downloaded but unconsumed snapshot and
an open journal remain active even after their producer joins. If a wider
phase is necessary, first finish or durably park and protect all effects.
Request the wider grant without holding its predecessor guards and revalidate
the original intent. Maintenance waits for pins before taking exclusive
ownership so a pinned worker can finish. Missing identity
or an unclassified side effect requires global exclusion.

| Phase | Global | Target | Repository | Target commit |
| --- | --- | --- | --- | --- |
| Transfer and ingestion hash | shared | shared | exclusive | none |
| Exact publication verification hash | shared | shared | exclusive | none |
| Reference and manifest commit | shared | shared | exclusive | exclusive |
| Verification report and catalog merge | shared | shared | exclusive | exclusive |
| Full verification | shared | exclusive | none | none |
| Prune and cache deletion | shared | exclusive | none | none |
| Purge | shared | exclusive | none | none |
| Repair and grace cleanup | shared | exclusive | none | none |
| Cache garbage collection | shared | exclusive | none | none |
| Global reconciliation and unclassified effects | exclusive | none | none | none |
| Provider transition, drain and initialization | exclusive | none | none | none |

A scoped native Verify samples the target verification-catalog version after
hashing, rebuilds the report and catalog outside the target commit range, and
holds that range only to recheck the sample and write both artifacts. A changed
version resamples; the stale attempt writes neither artifact.

Only the isolated transfer and hash phases are candidates for long-running
overlap. Target-wide writers drain all active readers and producers on that
target. The exclusive target or global owner subsumes its narrower guards.
Preflight probes and unfinished-journal scans require their wider owner even
when the subsequent request selects one SHA. Until entry, side effects and
epilogue can each honor their row, the entire command retains the widest
required guard. A failed phase keeps all unresolved publication rights,
pins and reservations with its original attempt.

A short target commit includes fresh epoch, expected old reference, frozen
destination, policy and manifest identity checks. Serialize pointer updates
by admitted intent for the repository. An explicit later selection may
make an older retained generation current. Out-of-order completion of a
superseded attempt must never do so. Reuse verified retained content for
aliases resolving to the same SHA only inside the same target and repository.
Preserve each request's admission and result provenance. Repair preserves
the generation of the replaced revision. New identities must survive
prune, purge, interrupted preparation and restart without allocation reuse.

Pin each exact publication through verification, report persistence and
any operation reading it. The first verification-catalog sample binds the
joined Verify receipt in SQLite before the worker can write its report or
catalog entry. The issuer accepts the worker's final prepared delivery only
after the original commit guard confirms those writes. Stopped recovery
requires the exact report and catalog evidence for the retained receipt.
Retain repair grace and existing consumer copy
rules. A queued, canceled or timed-out observer cannot release a pin. No
worker heartbeat, free flock, reconnect or elapsed lease proves termination.
Require the admitted process incarnation and all delegated producer threads,
processes and descendants joined or independently proven stopped, followed
by exact transaction and target reconciliation. Unknown effects retain
ownership even after the worker process dies.

## Protected local custody

One selected controller can coordinate claims under the enrolled exclusive
archive flock. A protected transition first freezes admission, drains the
provider and both worker roles and reconciles outstanding attempts. The
controller duplicates the actual held open file description during this
transition. Its live process identity, selected profile, kernel flock and
original linked inode are checked together. Reopening the file cannot perform
this handover. Passive exclusion after the original process dies grants no
right to execute or reassign work.

All claim locks are Linux open-file-description byte-range locks on that
same local inode. Each grant opens a distinct description for its byte locks.
Disjoint byte bands encode target barriers, repository mutation and target
commit. The owner and global barrier have fixed offsets. A digest collision
adds contention. A nonblocking acquisition closes its partial grant on
conflict. An interrupted target commit keeps its range through reconciliation.
Taking a fresh protected transition can change scheduling back to global
under the same flock. The owner keeps its alias across an uncertain SQL
commit, and transfers release to the still-live transition only after a
definitive outcome. Existing archive command entry continues to require
its original global exclusion.

An issued claim can pin the authenticated worker process and its original
nondelegated unit before reporting readiness. Recovery proves the pidfd,
session and group stopped and the original unit retired before reconciling
the exact claim. A newly occupied unit name supplies no such proof. A lost
reply, failed rollback check or failed reconciliation retains the guard.
SQL and peer custody do not convey publication or target filesystem rights.
External transfer or hashing additionally requires independent, continuous
exclusion across custodian death and a qualified least-privilege launch.
[Local custody](../../src/hfcache/archive_scope.py) and the
[kernel contention tests](../../tests/unit/test_archive_scope.py) define
the control-plane boundary.

## Budgets and fallback

The selected native controller accepts a local handover only through a
separately commissioned operator endpoint. A host operator observes the
original issuer, publishes an immutable root-owned approval and submits its
ID and digest over that endpoint. The approval binds the exact original
process, selection, execution, kernel lock identity, protected qualification,
prior mode and observation revision. The issuer checks the root peer and the
approval before draining. Worker and provider credentials retain their
existing authority. No HTTP, MCP or worker message can select a mode.

The controller drains dispatch and reserves the exact delivery digest in one
SQL transaction before sealing its first receipt. A positive mode change
releases the physical transition hold. The independent delivery digest keeps
new admissions blocked until the original pending and completed receipts are
durable. A restarted issuer checks the selected row even if the operator
endpoint is absent or its directory was replaced. Guarded startup can settle
the original completed global return without repeating the transition.
An exact replay reads the previous disposition. The operator receipts record local
authorization and delivery. The selected database and original kernel owners
continue to determine actual execution state. A completed switch leaves job
dispatch drained. The protected qualification and original lock proofs still
apply on both edges. A restarted controller cannot reuse an approval addressed
to its predecessor.

A root operator can separately change claim dispatch within the selected mode
on a commissioned effect-capable issuer. The original listener binds a one-shot
instruction to the full live observation and consumes its revision on delivery.
Resume revalidates the whole idle cohort, unchanged lock inodes and current
selected owner before the guarded SQL commit. Drain closes claims and leaves
active effects and their reporting channel under original custody. Only a
separately approved handover changes archive mode.

During an orderly stop, the original issuer accepts only a fresh return
to global mode. Systemd's `deactivating/stop-sigterm` state permits the
host operator to address that live process for observation and handback.
Each operation pins the same invocation, pidfd, cgroup and qualified
artifact as in the running state. Worker enrollment, a new scoped switch
and provider effect authority continue to require their normal running
profile. Keep the broker available until the issuer has drained and exited.

The initial runtime budget remains one active workflow with its existing
bounded producer and configured file worker limit. An initial scoped fixture
can exercise two unrelated workflows, with two aggregate file workers and two
hash workers. Count the actual granted workers of each active phase. Reserve
remaining download, staging/copy and uncertainty costs against the same
underlying quota across targets unless independence is proved. Recheck free
space before allocating and committing. Paused or uncertain attempts retain
their unspent reservations. No SQL transaction spans these checks.

The effect-capable worker first obtains a read-only planning ticket bound to
one admitted intent, registered worker and original controller. Frozen plan
identity, the latest successful exclusive native validation of the same
physical target and publication policy under this boot and authority
selection, and a fresh physical sample are prerequisites for its claim. Admission
charges the selected capacity domain and aggregate slots in the same writer
transaction that seals the repository grant. Older planning-only grants and
effect admissions exclude each other. A capacity revision change invalidates
a sample taken before the competing transaction. The SQL writer stores the
exact plan digest and carries forward unresolved charges on restart.
After a protected stop, the observer may identify an entirely private
closed spool and prove absence of publication at its SHA. Only explicit
reconciliation of that exact transaction can relinquish its future use.
A retry creates a new transaction. Original bytes remain subject to ordinary
staging grace and exclusive maintenance. Unexplained or partial effects
continue to hold the original reservation.

A protected handover first holds admission and dispatch, then proves the
actual provider and workers drained, including pending reports and children.
Reconcile affected SQL and archive evidence and keep the original lock inode,
registration and broker custody. A controller selects serial scheduling only
at this boundary. Resume under the same selected database and epoch rules.
Queued jobs, permanent bindings, reservation history, manifests and references
survive. Handover to another owner needs its independently authenticated lock
transfer. Uncertain custody stops the transition. Operational selection of a
scoped mode requires crash, overlap, maintenance and fallback qualification.

## Consequences and alternatives

A commissioned single-attempt service may place its original producer and phase
children in a dedicated nondelegated unit. The stable executor keeps the role
lock. Reuse of the numbered service requires fresh enrollment and a reconciled
predecessor. The original issuer can inspect a stopped attempt under its retained
target and repository ranges while unrelated services continue. That authority
requires the original service cgroup to have been deleted, positive role and
activation locks and an independent registered observer limited to reading the
original target. The issuer must retain the ranges until the observer has joined
and both the SQL disposition and physical retirement are durable.

The original preparation slot can seal a workspace. A scoped writer that
uses joined bytes for publication also needs a distinct Root enrollment.
The writer and issuer bind the digest of that same enrollment to the plan,
claim and every live authorization. Its cold Sync plan requires the Hub's
strong ETag, immutable commit and exact length for each direct member. The
joined byte digest remains the archive's independent integrity measurement.
An existing preparation receipt conveys no publication authority.

The schema 22 capacity proposal accepts the publication slot's original
enrollment digest as one additional field on a transfer. The issuer checks
it against the ticket and the protected slot before sealing the claim. The
database retains the complete canonical proposal and its digest alongside
the allocation. Stopped inspection reads those original bytes. Inferring
enrollment from a later slot or dropping it from a stored proposal would
break that chain. Preparation and Verify retain their schema 21 shapes.
The protected upgrade replaces the insertion guard and preserves all
existing allocation rows and migration checksums.

The issuer increments the target catalog version at acknowledgement of each
reference or catalog commit while it still holds the commit range. Catalog
samples taken during the reference write cannot authorize a later catalog
swap. An unfinished exchange retains the commit range for reconciliation.

A per-SHA lock would allow two revisions to change the same current reference.
Independent per-job limits would multiply file workers and double-spend free
bytes. Per-target SQL writers would introduce another authority for job history.
Keeping the wider owner costs parallelism during probes, recovery and cleanup,
and permits ordinary indexed reads to continue against committed SQL state.

This extends [AD-17](ad-17.md) and [decision 183](decision-183.md) with
requirements for narrowing execution. Both existing runtime exclusions remain
in force. See the [phase compatibility tests](../../tests/unit/test_archive_ownership_contract.py)
and [command service](../../src/hfcache/services/commands.py).

## Confined observation of the original host mount table

The native peer and activation witness also observe the original owner's
exclusive flock in the kernel lock table. Reading this table can span kernel
buffers. Changes to unrelated locks can make one listing skip or repeat an
entry while the original open file description continuously holds its flock.
Use a bounded number of freshly opened listings for a missing or repeated
matching row. Require a single granted whole-file exclusive flock on the
enrolled device and inode for the pinned owner in one listing. A conflicting
holder or mode refuses immediately. Preserve the original peer, pathname,
and process-lifetime checks across observation and retain the hold on failure.

The commissioning observer pins each handle with `O_PATH` so its pathname
and mount ID describe the same object across descriptor reuse. It may repeat a
legacy task's full handle scan when a listed descriptor disappears before
pinning and its number is already in use again. Each retry retains prior mount
observations and requires the same task birth and credentials. A positive
retained-handle finding or an incomplete final scan keeps admission closed.

Retain bounded native slot, supervisor and recovery-observer exception
diagnostics in the local service journals. The named fixture can also report
authenticated control, capacity, prepared-receipt and recovery refusals. Report only the
fixed operation or exception class and package source locations. The issuer's
bounded diagnostic retains the peer PID and thread for correlation. The
original durable and physical evidence remains the source of disposition.

The privileged witness establishes PID 1's PID and mount namespace identities
on both sides of opening its read-only `/proc/1/mountinfo` descriptor, before
applying Landlock. Linux binds that open file to the process root and mount
namespace. Rewinding and reading it measures the live table in the originally
qualified namespace. The open descriptor keeps that namespace and root pinned.

After confinement the witness checks its own original PID namespace and boot.
For each challenge it compares bounded reads of the original kernel table
with fresh reads from PID 1, before and after checking all required projections.
The full mount IDs and records must agree. This detects a changed namespace
even when its mount paths and exports look identical. The witness declines the
challenge on a read failure, a changed source or an unstable table. Landlock
continues to deny inspection of another process's namespace links.

The named disposable issuer may retain bounded diagnostic locations for
refused planning and claims. The original server still closes a rejected
exchange and counts it. A diagnostic identifies compiled application code
in the selected capsule. Request contents, exception text and local variables
stay private. Job state, physical retirement and disposition each require
their own evidence.

The joined spool and the materialized cache copy require independent content
checks. The worker retains their measured bytes in the same attempt and item.
The final content-read total includes the authenticated spool hash count and
the bytes actually hashed in the cache pass. The cache journal continues to
describe the cache pass itself. The worker still refuses a final denominator
that differs from its accumulated reads.
