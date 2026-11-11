# Stage 1: Database-backed reads

| Field | Value |
| --- | --- |
| Status | completed |
| Created | 2026-11-10 |
| Authorization | User stage-1 implementation instruction, 2026-11-10; owned validation only |
| Reviewed baseline | `2488e71025eba5e3e2c9015fa46676148e17dcf3`; revalidate the live checkout before activation |
| Selector | Existing [current plan](current.md), updated only during authorized activation |
| Program context | [Bundle router](support/stateful-control-plane/README.md) |

## Outcome

Make normal library, repository and metadata reads fast and independent of NFS/Hub
availability by serving a validated SQLite projection. Preserve the existing writer,
configuration installation and non-resuming operation semantics during this stage.
The index is a rebuildable read model, not a second source of operator intent.

The indexed UI, API and all fourteen existing MCP tools must share the same query
semantics. Users see meaningful last-observed status and can browse during an archive
outage; they do not receive fabricated empty inventory or a claim of live verification.

## Entry conditions and dependency

None; this is the first stage.

No preceding stage is required. Revalidate the live repository against the source map,
inspect the current selector and resolve task-ID/path collisions before activation.
Establish an owned fixture environment and current safe gate baseline. Any unrelated
active work must be reconciled without assuming this draft supersedes it.

## Scope and non-goals

In scope: local database lifecycle and versioned migrations, one default target in
the model, validated ingestion of existing metadata, background reconciliation,
indexed query services, versioned read contracts, matching browser/API/MCP clients,
performance/resilience instrumentation, operator documentation and tests.

Out of scope: database-owned configuration, durable job execution, new job retry or
cancellation semantics, additional NFS shares, archive-lock relaxation, Kubernetes,
PostgreSQL, model downloads via HTTP, changes to the fourteen-tool MCP allowlist,
new library features or production conversion. Existing original-job UX remains
until stage 2; stage 1 must not delete its safety controls as cosmetic cleanup.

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

### Separate indexed observations from live authority

Adopt the versioned observation contract in the stage-1 read reference. Keep the
legacy v1 mutation/observation and protected configuration paths authoritative.
The new read profile must not relabel stale SQL rows as a live filesystem scan.
Choose and document exact new REST resource names and bootstrap/read-schema
capabilities before changing adapters or generated browser types. New read clients
never silently fall back to legacy filesystem work.

### Establish storage and schema foundations

Use one controller-owned SQLite write lane and bounded read connections. Place the
file and sidecars outside the archive; verify supported filesystem/runtime behavior.
Prefer `sqlite3` without introducing an ORM or broker. Schema migration checksums,
application identity, schema compatibility and independent projection generations
must be present from the beginning. The initial database models target identity and
placement even though only the existing target is usable.

Store normalized query fields and exact evidence identity rather than one giant
serialized catalog. Import immutable manifest/card/report evidence under its original
identity. Bound work and object sizes without silently dropping legitimate rows;
explicit incomplete/unsupported observations are part of the result.

### Make ingestion independent of requests

A bounded collector reads legacy authority and sends import units to the controller.
It does not consume request-worker capacity and cannot mutate the archive. Initial
and full reconciliation establish coherent source scope before promoting a generation.
A half-import is invisible as a complete catalog. Completed source mutations produce
refresh hints, but periodic/startup reconciliation closes lost-hint and external-edit
windows. A failed scan preserves last-known data and marks it stale. Deletion requires
positive or complete-scan evidence.

### Bound SQL and browser work

Use one short read transaction for library rows, requested facets/counts and coverage.
Preserve literal casefold search, tag provenance, configured/archived distinctions,
exact publication identity and same-variant predicates. Do not use per-row queries,
a full projection hash or live metadata inspection to serve one page. Keep immutable
file/report paging separate from the compact library result.

The UI consumes matching generated contracts and renders concise stale/initializing
states. Reading data does not start refresh jobs. Existing Refresh means a fresh
read of the indexed state, not a hidden archive scan. Details expose observation
provenance progressively; normal browsing should not require learning the ingestion
protocol. Auth changes invalidate private state without silently rebinding results.

### Measure before calling it faster

Capture baseline request fan-out and filesystem work in owned fixtures. Use real
SQLite and reproducible catalogs for parity, failure and performance checks. The
shared benchmark specifies proposed latency, concurrency and freshness criteria.
Required outage tests deny archive/Hub access on the entire indexed query path,
including middleware/bootstrap dependencies, not just inside an isolated SQL helper.

## Work packages

Task records own status, dependencies, execution notes and validation. This ordered
routing table deliberately does not duplicate task status. Default execution is one
package at a time; authorized independent coding uses isolated worktrees and explicit
file ownership, not concurrent writers to one checkout.

| Order | Task | Outcome |
| --- | --- | --- |
| 1 | [DBR-001](tasks/dbr-001-read-model-contracts.md) | Establish baseline and indexed-read contracts |
| 2 | [DBR-002](tasks/dbr-002-sqlite-lifecycle.md) | Implement local SQLite ownership and migration lifecycle |
| 3 | [DBR-003](tasks/dbr-003-projection-schema.md) | Build the target-aware projection schema and indexes |
| 4 | [DBR-004](tasks/dbr-004-validated-ingestion.md) | Implement validated import and bounded reconciliation |
| 5 | [DBR-005](tasks/dbr-005-refresh-and-health.md) | Connect refresh hints and isolated health observations |
| 6 | [DBR-006](tasks/dbr-006-indexed-queries.md) | Implement coherent indexed query services |
| 7 | [DBR-007](tasks/dbr-007-read-transports.md) | Wire versioned REST, MCP and reader clients |
| 8 | [DBR-008](tasks/dbr-008-indexed-web-library.md) | Switch Library and repository views to indexed reads |
| 9 | [DBR-009](tasks/dbr-009-read-resilience-performance.md) | Prove read resilience and performance targets |
| 10 | [DBR-010](tasks/dbr-010-read-stage-acceptance.md) | Close stage 1 with compatibility and documentation acceptance |

## Documentation deliverables

Update existing discovery/API/MCP/server/schema contracts and the Library, repository
details, browser troubleshooting and development guides with each changed behavior.
Create a database/read-index operator section only where there is no existing owner.
Explain setup, last-observed freshness, unavailable storage, explicit rebuild and
read-profile rollback. Remove or consolidate duplicate filesystem-scan advice only
for profiles it no longer describes; keep legacy instructions clearly scoped.
Amend relevant architecture/invariants/ADRs in the same implementation package.
The last task reviews navigation and obsolete text; it does not defer earlier docs.

Every implementation package must update the affected human documents, examples,
contracts and tests together, or record a justified no-impact conclusion. Creating,
consolidating or removing a human document requires an owner and link/example review.
Execution records stay in `docs/agents/`; supported product instructions do not depend
on these plans. Preserve retained agent history, technical IDs and provenance.

## Acceptance and validation

- The indexed read matrix is implemented through shared services, including all
  fourteen existing MCP tools, with exact identity and explicit observation freshness.
- Indexed reads perform no NFS/Hub work, including while the collector is blocked;
  unavailable/missing projections never masquerade as successful empty results.
- Quiescent parity tests preserve search, variants, tags, manifests, verification,
  reports, pagination and authorization semantics; intentional contract changes are
  versioned and documented, with compatible legacy paths retained deliberately.
- Import/rebuild/checkpoint/crash/error tests prove old data is retained until a
  validated replacement is visible. Current auth/redaction remains effective.
- Reproducible benchmark results meet the shared targets or an explicitly approved,
  documented amendment. There are no fabricated production measurements.
- Unit, integration, real API browser/MCP tests and the strict web/build source gate
  pass; all changed human workflows and references are current and navigable.
- The completed task records distinguish source acceptance from any unperformed
  installed rollout. Stage 2 remains draft and the selector is cleared on completion.

Use the concrete test layers and evidence requirements in the shared testing reference.
Run focused unit/integration/functional checks at each work package and the applicable
repository gate. [DBR-010](tasks/dbr-010-read-stage-acceptance.md) owns integrated
stage acceptance, including `scripts/check.sh --require-web --with-build` and required
owned-environment checks that are not part of that script. A required failure or
missing prerequisite blocks completion; a source gate does not prove a deployed host.
The original supplied bundle was planning material. Actual implementation and
acceptance evidence lives in the task records.

## Completion

Accepted2026-11-11 for source and owned-environment stage1 implementation in this
local commit. All ten DBR packages completed. The final strict
`scripts/check.sh --require-web --with-build` passes, with990 frozen non-agent
inputs rehashed unchanged. Final integrated/profile/parity/auth, real namespace/
missed-hint reconciliation, large built-UI and10k-repository/20-reader benchmark
acceptance pass. Exact commands, failed attempts, source identities and limitations
are in [DBR-010](tasks/dbr-010-read-stage-acceptance.md) and its dependencies.

Warm repeated-query targets pass with a narrow file-page margin. Bounded cold
query refusals, fixture/REST-bearer scope, unknown physical SSD backing and the
excluded early default intent-lock validation attempt remain explicit. Installed
rollout and production performance require separately authorized procedures and
prerequisites recorded in DBR-010. The active selector is cleared. Stages2–5 remain
draft. Original supplied task/history/provenance records remain preserved.

## Migration and rollback

A matching legacy-read profile is the rollback path while legacy files remain the
sole write authority. Stop the collector and read-index writer cleanly before backup
or replacement. Preserve failed index evidence; rebuild a new projection rather than
overwrite an unknown format. Switching read profiles must select matching client
contracts and cannot trigger archive jobs. No payload movement or archive downgrade
is part of this stage.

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

- 2026-11-10: Activated stage 1 only against baseline `2488e71`; DBR-001 selected.
