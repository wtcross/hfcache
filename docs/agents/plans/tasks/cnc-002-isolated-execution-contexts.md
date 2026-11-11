# CNC-002: Remove shared mutable execution state

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 4: Controlled concurrency](../2026-11-10-plan-controlled-concurrency.md) |
| Depends on | [CNC-001](cnc-001-resource-conflict-contract.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Make command workers safe to run independently before any real overlap is allowed.

## Required context

CNC-001 audit; stage-3 target context and stage-2 worker protocol; download producers, caches, progress callbacks and reporting state.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Move mutable per-run state, temporary names, caches and progress accounting into immutable-identity-bound job/item/attempt contexts.
2. Ensure download/hash workers cannot call publication or maintenance paths directly; route those effects through the target owner.
3. Retain unique staging/cache ownership and exact target/repository binding, including producer join/drain guarantees on failure and cancellation.
4. Remove hidden global-catalog read/merge/write assumptions or retain their explicit wider owner. Do not share non-thread-safe clients/connections across execution contexts.
5. Keep scheduler concurrency at one while refactoring and preserve existing outcome/report semantics.

## Acceptance criteria

- Parallel-capable contexts have no unowned shared mutable mutation state.
- A late progress callback cannot modify another attempt or a completed result.
- Staging/producers are attributable and joined before ownership is released.
- Serial behavior and existing archive-format guarantees remain unchanged.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update developer/architecture and worker troubleshooting references with actual ownership boundaries. Keep thread/process mechanics out of common Sync instructions.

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
| Unit | Test context isolation, unique paths/IDs, stale callbacks and producer lifecycle. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run serial regression and controlled multi-context tests without enabling concurrent publication. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Execute cancellation/failure/drain of owned fixture jobs and verify exact producer termination and preserved staging evidence. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
