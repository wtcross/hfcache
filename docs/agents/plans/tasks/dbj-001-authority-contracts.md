# DBJ-001: Specify database-owned intent and job lifecycle

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBR-010](dbr-010-read-stage-acceptance.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Define the authority cutover, supported job state machine and normal user workflows before replacing legacy behavior.

## Required context

DBR-010; `config.py`, `api/operations.py`, `api/runner.py`, `api/intents.py`, protected configuration/host outcomes; `docs/configuration.md`, `docs/job-recovery.md`, ADRs 114/115/164 and their current amendments; recovery reference.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Inventory all current configuration writers, command admissions, scheduled clients, private verifier state and host-effect stores. Identify which remain deployment-only or legacy history.
2. Specify job/item/attempt states and allowed transitions, immutable command fields, principal/idempotency scope, retry/cancel semantics and exact outcome/report mapping.
3. Define database authority selection, legacy request namespaces, schedule handoff and missing-database refusal; explicitly supersede the non-resuming policy where new jobs require it.
4. Define the normal Library/Jobs/Settings experience and a scoped advanced legacy recovery path; do not make browser local storage a submission prerequisite.
5. Allocate needed ADRs and update the invariant/contract relationships. Settle sensitive-field exclusion and worker authority before storing command bodies.

## Acceptance criteria

- Every current mutating route/store has a cutover or retained-authority disposition.
- Crash/retry/cancel transitions and legacy unknown outcomes have explicit, testable semantics.
- Protected bootstrap and editable product intent are clearly separated.
- The plan retains global archive serialization and no new MCP capabilities.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update configuration/jobs/API/security/recovery contracts and related ADRs. Establish the user-document replacement map; do not publish unimplemented workflow steps as already available.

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
| Unit | Add transition/DTO contract fixtures including invalid states, secret-bearing commands and legacy-namespace refusal. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Inventory representative actual legacy fixtures and map their admissions/results/host effects to proposed persisted records without executing them. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Walk Save, Sync, reconnect, retry-failed-items and inspect-legacy-history scenarios as acceptance cases with precise expected UI outcomes. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
