# STG-004: Route jobs through exact target contexts

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [STG-003](stg-003-host-storage-provider.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Execute existing archive algorithms against the intended target without global-path leakage.

## Required context

STG-002/003; worker protocol, command services, archive layout/preflight, publication/verification/recovery code; capacity policy and current global lock.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Resolve a validated target snapshot into an immutable execution context; remove hidden singleton-root access from execution paths without allowing caller-chosen raw paths.
2. Recheck provider/mount/sentinel/spec and relevant policy before each mutating attempt, regardless of cached Ready status.
3. Route cache, staging, publication, reports and recovery evidence consistently within the chosen target's layout. Keep same-filesystem invariants and explicit copy accounting.
4. Preserve the existing global mutation exclusion across all targets in this stage; do not smuggle concurrency changes into path refactoring.
5. Carry target identity through exact publication results, job recovery, verification confidence and retained evidence. Reused SHAs on another target cannot inherit physical verification.
6. Drain or refuse disable/unmount operations while relevant workers still own target resources.

## Acceptance criteria

- Jobs for two targets affect only their admitted target roots and evidence scopes.
- Wrong/missing remounted storage is caught at execution even after an earlier successful health observation.
- Global serialization and old consumer publication guarantees remain unchanged.
- Target-local recovery cannot accidentally inspect/repair a same-named repository on another target.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update worker/architecture/recovery and operations references with target scope. Explain destination-specific job failures and drain requirements without requiring users to learn internal layout classes.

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
| Unit | Test target context/path construction, authority revalidation and target-qualified result/verification identity. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run sync/verify/prune/repair fixtures against two isolated roots with identical repository/SHA names and inject mount-binding changes. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Submit jobs to each target through the real API and inspect actual files/manifests/results, including target disable during queued work. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
