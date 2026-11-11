# DBJ-010: Close stage 2 and review obsolete documentation

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-009](dbj-009-authoritative-state-adversarial.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Accept one database-owned control plane with a simpler user experience and a safe deployment handoff.

## Required context

All DBJ tasks; full stage acceptance; documentation-maintenance; current workflow/release and source gate requirements.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Re-run final strict web/build gate, migration/restore/retry and browser-no-storage journeys on the final relevant tree.
2. Review authority maps against all remaining routes, timers, helpers and old stores; no hidden dual-write or auto-fallback path may remain.
3. Perform the human navigation walkthrough for add/save/sync/observe/retry/backup/restore and inspect-legacy-history. Remove unnecessary pages/sections only after moving valid requirements and fixing links/tests.
4. Document source acceptance separately from site-specific cutover authorization and installed results. Preserve all old evidence needed for eventual operator migration.
5. Complete task/plan evidence, clear selector and leave stage 3 draft; do not deploy or enable schedules as a side effect.

## Acceptance criteria

- Stage-2 acceptance is fully evidenced and the normal UI no longer depends on original-job ceremony.
- Required source/owned tests pass; release/cutover holds are explicit, not reported as deployment success.
- Human guides have current canonical owners and do not depend on agent plans.
- The global archive lock, credentials and consumer safety constraints remain in place.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Finish consolidation/removal records, test examples and navigation. Retain agent history, ADR identity and necessary legacy recovery guidance. Add concise agent routing for implemented job/database areas only.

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
| Unit | Rerun targeted tests affected by final contract/doc changes and ensure negative compatibility cases remain enforced. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run final one-owner, legacy import, backup/restore and closed-authority integration acceptance. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Run `scripts/check.sh --require-web --with-build` and required real-API operator/user journeys not covered by that gate. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
