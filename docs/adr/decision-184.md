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
any operation reading it. Retain repair grace and existing consumer copy
rules. A queued, canceled or timed-out observer cannot release a pin. No
worker heartbeat, free flock, reconnect or elapsed lease proves termination.
Require the admitted process incarnation and all delegated producer threads,
processes and descendants joined or independently proven stopped, followed
by exact transaction and target reconciliation. Unknown effects retain
ownership even after the worker process dies.

## Budgets and fallback

The initial runtime budget remains one active workflow with its existing
bounded producer and configured file worker limit. An initial scoped fixture
can exercise two unrelated workflows, with two aggregate file workers and two
hash workers. Count the actual granted workers of each active phase. Reserve
remaining download, staging/copy and uncertainty costs against the same
underlying quota across targets unless independence is proved. Recheck free
space before allocating and committing. Paused or uncertain attempts retain
their unspent reservations. No SQL transaction spans these checks.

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

A per-SHA lock would allow two revisions to change the same current reference.
Independent per-job limits would multiply file workers and double-spend free
bytes. Per-target SQL writers would introduce another authority for job history.
Keeping the wider owner costs parallelism during probes, recovery and cleanup,
and permits ordinary indexed reads to continue against committed SQL state.

This extends [AD-17](ad-17.md) and [decision 183](decision-183.md) with
requirements for narrowing execution. Both existing runtime exclusions remain
in force. See the [phase compatibility tests](../../tests/unit/test_archive_ownership_contract.py)
and [command service](../../src/hfcache/services/commands.py).
