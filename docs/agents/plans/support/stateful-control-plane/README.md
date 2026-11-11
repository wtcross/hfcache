# Stateful control-plane implementation bundle

## Start here

This bundle proposes five separately activated stages for hfcache. Read this page,
then the selected stage plan and its next eligible task. Load a supporting reference
only when that task names it. Do not load all plans, tasks, ADRs or history by default.

The desired product is a responsive library, ordinary server-owned jobs and named
storage destinations. SQLite is the initial database; immutable model/dataset bytes
and portable manifests remain on NFS. Parallel transfers do not require multiple
processes opening the SQLite file.

## Plans

| Stage | Plan | Main result |
| --- | --- | --- |
| 1 | [Database-backed reads](../../2026-11-10-plan-database-backed-reads.md) | Rebuildable, target-aware indexed reads with explicit observation freshness. |
| 2 | [Database-owned configuration and jobs](../../2026-11-10-plan-database-owned-configuration-and-jobs.md) | One durable owner of library intent and accepted work; normal job UX. |
| 3 | [Multiple storage targets](../../2026-11-10-plan-multiple-storage-targets.md) | Register approved NFS shares and select a destination from the library. |
| 4 | [Controlled concurrency](../../2026-11-10-plan-controlled-concurrency.md) | Concurrent unrelated transfers, scoped ownership and capacity protection. |
| 5 | [Kubernetes deployment](../../2026-11-10-plan-kubernetes-deployment.md) | A single-controller deployment with persistent local-filesystem DB storage and fenced target executors. |

All five plans were supplied as **drafts**. The current selector and individual
plan/task records own subsequent authorized activation and execution state.
Requesting this bundle alone did not authorize application
implementation, plan activation, production access, deployment, push or publication.
The supplied [stage-1 goal](stage-1-goal.txt), when issued as an implementation
instruction, authorizes stage 1 only. Completion does not activate stage 2.

## Repository organization and authority

The baseline reviewed for this bundle is main commit
`2488e71025eba5e3e2c9015fa46676148e17dcf3`, checked on 2026-11-10.
It replaces the earlier review's source snapshot; re-read the working checkout at
execution time. Current `docs/agents/planning.md` permits repository planning,
assigns recorded task status to task records and uses a selector to identify work.
The baseline selector reports no active plan. That is evidence about the reviewed
commit, not authority to overwrite a newer local selector.

This archive adds only new planning material beneath `docs/agents/plans/`. It does
not include a replacement `current.md`, `AGENTS.md`, progress log, human guide or
preassigned ADR. It must not overwrite unrelated records. Existing histories,
snapshots and provenance manifests remain intact.

Activation procedure for an authorized implementation session:

1. Read `AGENTS.md`, applicable scoped instructions, Git status/recent history,
   `docs/agents/planning.md`, `workflow.md`, `invariants.md` and relevant environment
   restrictions. Follow the live repository's policies over stale bundle assumptions.
2. Inspect `docs/agents/plans/current.md` and relevant handoff/progress entries.
   Reconcile other active work without deleting it or treating old authorization as
   renewed. Recheck all proposed task IDs and destination paths for collisions.
3. Activate only the authorized stage plan. Update the existing selector in place
   to its plan and next task; preserve relevant history and record any authorized
   pause. Task records alone own task status, dependencies and completion evidence.
4. Work one coherent package at a time. Keep transient assignments in the execution
   system; use isolated worktrees for approved parallel coding and one writer in a
   shared checkout. This is unrelated to stage 4's runtime concurrency.
5. Maintain contracts, human documentation and tests with implementation. Record
   actual evidence in the task and appropriate existing agent progress/handoff
   location. Follow current commit policy; this bundle does not impose a new
   mandatory commit-prefix convention or grant push rights.
6. Complete the plan only against its acceptance. Clear active selection when done,
   retain records and stop. Leave later stages draft until separately authorized.

The task families DBR, DBJ, STG, CNC and K8S are proposed bundle-local work-package
names, not new technical invariant or ADR namespaces. Resolve any live collision
consistently before activation. New ADRs use the next unused existing
`decision-NNN.md` number after inspecting the current index.

## Reference router

| Question | Load |
| --- | --- |
| What changes authority at each stage? | [Architecture and authority](architecture-and-authority.md) |
| Which reads become indexed and what does freshness mean? | [Stage 1 read contract](stage-1-read-contract.md) |
| What can be rebuilt, retried or rolled back? | [Migration and recovery](migration-and-recovery.md) |
| Which tests and evidence are mandatory? | [Testing and acceptance](testing-and-acceptance.md) |
| Which human documents should change, and how? | [Documentation maintenance](documentation-maintenance.md) |
| Which repository and upstream sources informed the bundle? | [Source map](source-map.md) |
| How is stage 1 started? | [Goal prompt](stage-1-goal.txt) |

These support files are agent design/planning material, not newly authoritative
product documentation. Implemented guarantees must be moved into the appropriate
human contracts/ADRs in the same work package. Human guides must not link here to
explain supported product behavior.

## Extraction and verification

Inspect the archive member list before extracting. Extract from the repository root
with a tool that refuses to overwrite existing files. For the supplied tar archive,
GNU tar supports `--keep-old-files`. A collision requires review, not `--overwrite`.
No installation script is included or run. Extraction does not activate a plan.

The supplied `SHA256SUMS` uses repository-relative paths and can be checked from the
repository root before editing. It covers the original bundle files other than
itself. It is distribution evidence, not a future source-of-truth for task state:
after implementation edits, checksum differences are expected. The packaging report
records only checks actually performed on this bundle, not application acceptance.

See the [packaging validation report](bundle-validation.md) for the exact scope of bundle checks.
