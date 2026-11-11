# Migration, crash recovery and rollback

## Stage 1: reversible read index

Import legacy configuration, exact reference/manifest/card observations, reports and
verification summaries into a separate local database. No legacy writes are removed.
Operate in shadow mode in owned fixtures, compare normalized results, and enable
indexed reads only through an explicit selected profile. A downgrade returns clients
to their matching legacy read contract; it does not republish or modify artifacts.

The index can be rebuilt after preserving diagnostic evidence, but not by overwriting
an unknown future schema. A rebuild is a background administrative action, never a
consequence of an ordinary GET. Distinguish DB failure from NFS unavailability.

## Stage 2: authority cutover is a one-way boundary until reconciled

The controlled migration must have a dry run and a resumable, versioned migration
ledger. The sequence is: inventory supported source formats; validate identities;
drain old mutation owners; freeze old admissions/config installation/schedules;
create consistent protected backups; import into an unselected database generation;
compare counts/digests and validate invariants; commit authority selection; start
new admission only after recovery checks. Keep old stores read-only as historical
sources and prevent old binaries/services from mutating them or the archive.

An explicit deployment mode points at database-owned state. A missing authoritative
database fails closed; startup must not create an empty replacement and fall back to
old TOML. Do not run two writable configuration sources, dual schedulers or two job
admission authorities. Compatibility routes delegate to the new owner after cutover.

Import legacy exact terminal outcomes as history, with original identities and
provenance. Import interrupted/uncertain records as unknown historical outcomes.
Never infer a replayable command from a route plus request digest. Preserve legacy
submission namespaces/tombstones so missing old history cannot make a retry new work.
The new job system can remove routine browser ceremony without rewriting historical
facts. Keep legacy diagnostics until the supported migration/rollback window ends.

After database-owned edits/jobs exist, restoring the previous binary/TOML is not a
safe rollback. Supported downgrade needs explicit freeze, export/reconciliation of
all newly owned intent and outstanding work, a compatibility check and a reviewed
operator handoff. Otherwise prefer forward repair. No automated destructive rollback.

## Publication protocol

Persist immutable execution intent, resolved SHA and attempt identity before staging.
Persist a prepared publication record containing the target, expected old reference,
new publication ID, manifest digest and ownership epoch before effectful publication.
The existing artifact engine still builds and verifies target-local staging, writes
its recovery evidence, publishes files/manifests and replaces references using its
proven ordering. Commit SQL availability/job completion only after exact evidence
is known. Reconciliation may finish bookkeeping but must not invent verification.

| Crash window | Required recovery behavior |
| --- | --- |
| Before job admission commits | No acknowledged job; same request identity can safely establish admission |
| After admission, before response | Repeated identical admission resolves to the same durable job |
| Claimed but no side effects | Reclaim only after ownership checks; create a new attempt within the same job |
| Transfer incomplete | Retain validated staging/checkpoints; retry only supported idempotent steps at the fixed SHA |
| Prepared, not published | Prove original owner stopped; validate existing staging or recreate safely |
| Files published, SQL completion absent | Match exact target/publication/manifest/reference evidence and finalize SQL; do not republish blindly |
| SQL completion committed, acknowledgement lost | Return stored terminal state; replayed worker events cannot change it |
| Conflicting or incomplete evidence | Preserve artifacts; mark only affected work/target needs-attention and require a reasoned action |

Cancellation is a requested state, not proof of worker termination. Initially require
queued cancellation and safe cooperative stopping only where the executor can prove
its boundary; never describe an uninterruptible transfer as stopped. A retry of failed
items retains original resolved revision intent unless the user explicitly requests
a new sync of the latest configured reference.

## Backup and restoration

Database-aware backups include authoritative schema/data, stable identities, events
needed for recovery and migration metadata. Credentials remain separate references;
protect backups as sensitive configuration/job history. Retain NAS snapshots as the
artifact protection mechanism. A backup's consistency does not imply that independent
NAS snapshots were taken at the same point.

Restore into an execution-paused state. Compare target UUIDs, manifests and publication
checkpoints with restored DB observations. Issue a new **deployment execution epoch**
not reusable by surviving old workers, and prove the prior publishers fenced before
allowing replacements. A stale DB may contain an already-executed queued job: do not
resume until reconciliation has ruled out or adopted its effects. Test DB older than
NFS, NFS older than DB, missing target and surviving old worker.

## Later stage boundaries

Stage 3 adopts the existing root as a default target without moving bytes or changing
its UUID. Disabling a target or changing desired destination cannot delete publications.
Duplicate roots and alias mounts must not create independent owners for the same data.

Stage 4 preserves old lock semantics until every shared mutation resource has an
identified replacement owner. A lease deadline alone never authorizes a second NFS
publisher. Keep a reviewed global-serialization fallback until concurrency evidence
is complete; selecting it does not roll back the database schema or history.

Stage 5 freezes the old host's admissions and proves executor drain, takes a final
DB backup, preserves target identities, and changes writer access only under an
explicit operator deployment scope. Start the Kubernetes controller paused and
reconcile before admission. Old and new platforms must not write simultaneously.
A pod deletion or a free local lock is not evidence that an old NFS writer stopped.
