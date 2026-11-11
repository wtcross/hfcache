# DBJ-007: Implement migration, backup and authority cutover

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-006](dbj-006-recovery-and-scheduler.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Provide an auditable transition to database-owned state with a tested recovery path.

## Required context

DBJ-002 through DBJ-006; legacy config/operation/intent/host stores and format validators; `docs/agents/release.md`; migration-and-recovery; sources S3–S4.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Build dry-run inventory/validation and an idempotent migration ledger. Import configuration and exact historical evidence without constructing runnable jobs from incomplete legacy records.
2. Require actual admission freeze/executor drain, disabled old schedulers and consistent protected backups before authority selection; validate counts, identities, digests and schema compatibility.
3. Select the new owner atomically and ensure compatibility routes delegate to it. Block old installers/binaries/observer paths from remaining independent mutation authorities.
4. Add database-aware backups and restore verification. A selected authoritative mode with a missing/future/corrupt DB fails closed, not back to legacy TOML.
5. Restore execution paused under a fresh deployment epoch, fence prior workers and reconcile DB/NFS skew before any retry. Preserve secret references and protect exported history.
6. Implement the downgrade barrier and documented export/reconciliation procedure; do not offer automatic rollback after new owned state exists.

## Acceptance criteria

- Repeating or interrupting migration cannot duplicate jobs, lose operator intent or create two owners.
- Legacy unknown outcomes and original namespaces remain preserved, inert and discoverable.
- Backup/restore drills cover DB-behind-NFS, NFS-behind-DB and surviving old workers.
- No fixture migration touches production configuration, locks, credentials or archives.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Create/update database backup/restore and migration/downgrade instructions with explicit prerequisites and irreversible boundaries. Keep release/execution evidence out of the human runbook.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

The procedures below are planned requirements, not executed tests. Add test cases to
the existing appropriate suites, then record their real file paths and exact commands.
Use real SQLite/process/storage boundaries where the procedure requires them; mocks
do not prove those properties. Full details are in the
[testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Required procedure | Result | Evidence |
| --- | --- | --- | --- |
| Unit | Test source-version acceptance, migration checksums/phases, field mapping and forbidden legacy replay. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run end-to-end migration/cutover/abort/restore on real DB and legacy temporary archives, injecting failures at each selection boundary. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Follow the operator runbook in an owned deployment fixture, verify old admissions are refused and new reads/jobs use one owner. | not_run | Planning-only bundle; owned validation only, not production authorization. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | not_run | Must accompany the behavior change. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | not_run | Record actual command, tree identity, date and outcome. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Not started. This task is part of a draft plan. On authorized activation, confirm its
dependencies, inspect the actual working tree and record implementation choices,
owned files, substantive checkpoints, blockers and the next concrete action here.
Keep ephemeral coordination in the execution system and canonical task status here.

## Completion evidence

None. Before marking completed, record the final relevant source/tree identity,
acceptance outcomes, exact unit/integration/functional/gate commands, human-document
dispositions, remaining separately authorized operator actions and commit or explicit
uncommitted-delivery state. Update the existing selector/progress handoff as required
without duplicating task status into a second tracker.
