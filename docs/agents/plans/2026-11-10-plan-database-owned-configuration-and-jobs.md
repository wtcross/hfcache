# Stage 2: Database-owned configuration and jobs

| Field | Value |
| --- | --- |
| Status | completed |
| Created | 2026-11-10 |
| Authorization | Explicit 2026-11-11 stage-2 implementation and owned validation instruction |
| Reviewed baseline | `2488e71025eba5e3e2c9015fa46676148e17dcf3`; revalidate the live checkout before activation |
| Selector | Existing [current plan](current.md), updated only during authorized activation |
| Program context | [Bundle router](support/stateful-control-plane/README.md) |

## Outcome

Make the database the sole application authority for editable library configuration,
accepted jobs and their execution history. Replace routine original-handle recovery
with ordinary server-owned jobs that survive reconnects and controller restarts.
Keep the archive publication engine and global mutation exclusion until later stages.

A user can save library changes without installing a whole TOML file, submit work,
close the browser and find the same job in a fresh authenticated session. Uncertain
legacy effects remain truthful historical evidence, not replayable new jobs.

## Entry conditions and dependency

[DBR-010](tasks/dbr-010-read-stage-acceptance.md) must be completed; canceled or missing evidence does not satisfy it.

DBR-010 must be completed with the read-model contracts and real validation evidence.
Rebase the design against the actual stage-1 schema and service seams. Establish a
backup/restore and migration fixture before changing authority. This stage needs its
own explicit implementation instruction; stage-1 completion does not authorize it.

## Scope and non-goals

In scope: authoritative product configuration, resource-level concurrency, durable
job specifications/admission, attempts/events/progress, typed worker coordination,
server recovery and scheduling, compatibility/import, normal job/configuration UX,
backup/restore/downgrade safeguards, documentation and tests.

Out of scope: additional writable storage targets, higher runtime concurrency, removal
of the global archive lock, PostgreSQL/HA, arbitrary workflows/shell execution, new
MCP commands, NAS provisioning and Kubernetes rollout. Protected listener/auth/secret
and host authority remain deployment configuration; database editing must not become
an unrestricted host administration interface.

## Progressive context loading

Read this plan and the next eligible task; the task owns its context and evidence.
Use the [source map](support/stateful-control-plane/source-map.md) to locate current
contracts/modules, then load only relevant sections and ADRs. The shared
[authority design](support/stateful-control-plane/architecture-and-authority.md),
[migration/recovery](support/stateful-control-plane/migration-and-recovery.md),
[testing requirements](support/stateful-control-plane/testing-and-acceptance.md) and
[documentation policy](support/stateful-control-plane/documentation-maintenance.md)
are references, not a requirement to preload every stage. Stage 1 additionally owns
its [indexed-read compatibility matrix](support/stateful-control-plane/stage-1-read-contract.md).

Current repository contracts remain authoritative until deliberately amended in the
same work package as behavior. Allocate ADR/invariant identifiers from current indexes;
this plan does not reserve them. Source files and tests referenced by a task must be
located again if earlier stages have moved them.

## Technical design and implementation constraints

### Own product configuration, not privileged bootstrap

Make repository intent, normalized tags, desired revision/enabled state, supported
policies and schedules relational state with per-resource versions. Keep endpoint
trust, credential sources, database location, listeners and privileged deployment
bindings protected. A normal tag change is a validated SQL transaction, not a sizing
job or root-helper installation. Adding a library entry offers Save and Save and sync;
Hub/storage availability is assessed by the job, not required merely to retain intent.

Freeze relevant configuration versions and nonsecret values into each accepted job.
A later edit must not silently retarget accepted work. Resolve a moving reference
once per job item before transfer and persist its exact SHA; automatic retries use
that SHA. A new Sync action can observe a newer upstream head. Removal/disable of
intent never deletes an already published revision.

### A durable job is the public object

Persist admission, principal-bound idempotency binding, validated specification,
initial state and first event in one transaction before acknowledgement. Use a small
closed command vocabulary, not a workflow language. Bulk sync is a parent job with
bounded per-repository items; attempts are execution internals. Keep authoritative
terminal outcomes and original domain report identities rather than derive them from
progress messages. Short-lived SQL claim transactions never encompass external I/O.

Retain compact bindings/tombstones independently of verbose history retention. Same
key/different request conflicts; same key/same request returns the existing job.
Coalesce conflicting active sync requests only when their desired scope/version
really agrees, never solely because display names match. Missing legacy history does
not authorize a new execution under an old request namespace.

### Keep recovery safe and server-owned

Move execution behind an authenticated typed internal protocol. The initial worker
stays on the current host and runs one globally serialized archive workflow, with
existing private verifier boundaries preserved. Workers cannot open SQL or choose
arbitrary paths, URLs or commands. Attempt/epoch-bound monotonic messages update the
controller; duplicate/out-of-order reports cannot regress terminal state.

Use explicit admission/execution/publication checkpoints and the reconciliation
matrix in the recovery reference. Start with automatic retries only for documented
idempotent steps and proven stopped owners. Preserve filesystem journals where they
bridge the SQL/publication gap. Cancellation is cooperative and cannot be reported
complete merely because observation stopped. Expose Needs attention only when server
recovery cannot resolve genuine ambiguity; keep its hold as narrowly scoped as proof
allows. Do not promise universal exactly-once external effects.

### Replace the routine ceremony, preserve diagnostic history

The browser loads jobs from the server and is not required to persist a local recovery
registry before submitting. Progress describes actual phases and measured work.
Use sequenced REST events with finite retention/resync and polling fallback; the feed
is not an MCP capability. Reconnecting asks for authoritative current state.

Retain legacy receipt/run/host-outcome identities in an advanced history view. Do not
convert uncertain legacy work into success or make it automatically runnable. Protected
host-side effects still require actual acknowledgement/reconciliation; SQL cannot make
an external helper operation atomic. Remove original-job controls from the normal
workflow only after equivalent server protection is implemented and tested.

### Migrate once, with explicit rollback barriers

Implement dry-run/import/drain/freeze/backup/verify/cutover as an idempotent migration.
After selection, compatibility command/config routes delegate to the database owner;
old TOML installers, receipts-as-admission and schedulers cannot remain concurrent
writers. Keep bootstrap deployment mode explicit so a missing authoritative database
fails closed. Application schedules start disabled during migration until a separate
operator transition proves the old timers/observers are drained and disabled.

Backups use database-aware snapshots. Restores pause execution and reconcile artifact
evidence under a new deployment epoch before any queued work resumes. Downgrading
past the authority cutover is a controlled export/reconciliation operation, not a
binary rollback. Test both DB-behind-NFS and NFS-behind-DB restoration.

## Work packages

Task records own status, dependencies, execution notes and validation. This ordered
routing table deliberately does not duplicate task status. Default execution is one
package at a time; authorized independent coding uses isolated worktrees and explicit
file ownership, not concurrent writers to one checkout.

| Order | Task | Outcome |
| --- | --- | --- |
| 1 | [DBJ-001](tasks/dbj-001-authority-contracts.md) | Specify database-owned intent and job lifecycle |
| 2 | [DBJ-002](tasks/dbj-002-authoritative-configuration.md) | Implement database-owned library configuration |
| 3 | [DBJ-003](tasks/dbj-003-durable-admission.md) | Implement transactional job admission and idempotency |
| 4 | [DBJ-004](tasks/dbj-004-worker-protocol.md) | Implement claimed attempts and typed worker coordination |
| 5 | [DBJ-005](tasks/dbj-005-progress-events.md) | Persist progress and resumable observation |
| 6 | [DBJ-006](tasks/dbj-006-recovery-and-scheduler.md) | Implement safe job recovery, retry and schedules |
| 7 | [DBJ-007](tasks/dbj-007-cutover-and-backups.md) | Implement migration, backup and authority cutover |
| 8 | [DBJ-008](tasks/dbj-008-simple-job-and-config-ui.md) | Replace routine original-job and configuration ceremony |
| 9 | [DBJ-009](tasks/dbj-009-authoritative-state-adversarial.md) | Prove durable-state failure and compatibility behavior |
| 10 | [DBJ-010](tasks/dbj-010-state-stage-acceptance.md) | Close stage 2 and review obsolete documentation |

## Documentation deliverables

Update configuration, API/CLI/client, server/security/schemas, operations/recovery and
web job/configuration/admin guides as their behaviors change. Create `docs/jobs.md`
only if it is the useful canonical human job reference; extend the database backup
and restore runbook from stage 1. Explain Save versus Sync, current job states, retry
scope, reconnect, cancellation limits and restore safety. Consolidate routine
original-handle instructions after replacement; retain an advanced legacy-history
procedure and required protected-host-effect troubleshooting until no supported
workflow needs it. Do not simply delete safety documentation to simplify the page.

Every implementation package must update the affected human documents, examples,
contracts and tests together, or record a justified no-impact conclusion. Creating,
consolidating or removing a human document requires an owner and link/example review.
Execution records stay in `docs/agents/`; supported product instructions do not depend
on these plans. Preserve retained agent history, technical IDs and provenance.

## Acceptance and validation

- Library/configuration edits are database transactions with per-resource concurrency,
  clear validation and no hidden sync/delete or privileged authority change.
- Accepted jobs survive controller/browser restart with stable identity, executable
  validated intent and truthful progress/outcomes. Duplicate delivery is safe.
- A fresh browser session, including unavailable local storage, can find and follow
  jobs without importing original handles. Legacy uncertainty remains preserved.
- Actual publication/host effects reconcile through tested checkpoints; stopped
  observation or expired leases never falsely prove worker termination.
- The import/cutover, legacy compatibility, authoritative-backup/restore and downgrade
  barriers are tested. There are no two writable intent or scheduling authorities.
- The global archive exclusion and read-only fourteen-tool MCP boundary remain intact.
- Unit/integration/real API browser/CLI tests and strict gate pass. Human documentation
  explains the new tasks and retains only the necessary legacy recovery path.

Use the concrete test layers and evidence requirements in the shared testing reference.
Run focused unit/integration/functional checks at each work package and the applicable
repository gate. [DBJ-010](tasks/dbj-010-state-stage-acceptance.md) owns integrated
stage acceptance, including `scripts/check.sh --require-web --with-build` and required
owned-environment checks that are not part of that script. A required failure or
missing prerequisite blocks completion; a source gate does not prove a deployed host.
No passing check or production benchmark is claimed by this planning bundle.

## Migration and rollback

Before authority selection, the migration may abort and retain the legacy owner.
After selection and any new database-owned state, do not automatically start the old
writer or restore stale TOML. Freeze admissions, preserve both stores, reconcile new
jobs/effects, export a reviewed compatible snapshot where possible, and require an
explicit operator downgrade decision. Restore drills must fence surviving workers;
a restored queue must not replay already completed external effects.

## Execution and handoff

On an explicit implementation instruction, reconcile the existing selector and mark
this plan active without deleting other work. Start only a task whose required
dependencies are complete. Preserve failed-check evidence and record specific blockers
and next steps before interruption. Do not advance a canceled dependency by assumption.
Maintain appropriate existing progress/handoff records and current delivery policy;
no new mandatory commit-prefix or publication permission is introduced.

Complete this stage only after its acceptance is evidenced and its human documentation
matches implemented behavior. Mark the plan completed, clear active selection and
retain all records. Later stages remain drafts until separately authorized. Record
installed rollout, NAS/storage changes, image publication and schedule enablement as
separate operator actions, never as implicit implementation steps.

## Lifecycle

- 2026-11-10: Drafted at the user's request; no implementation or deployment started.

- 2026-11-11: Activated on clean `01f94de` after completed DBR-010; stages 3–5 remain draft.

- 2026-11-14: Completed source/owned Stage2 acceptance in [DBJ-010](tasks/dbj-010-state-stage-acceptance.md) as this local commit; strict web/build and required owned checks passed, selector cleared, stages3–5 remain draft. Installed rollout, publication and schedule activation remain separately authorized.
