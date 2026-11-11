# CNC-001: Audit shared resources and specify the conflict contract

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 4: Controlled concurrency](../2026-11-10-plan-controlled-concurrency.md) |
| Depends on | [STG-008](stg-008-target-stage-acceptance.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Identify every resource previously protected by the global archive lock before narrowing exclusion.

## Required context

STG-008; `locking.py`, command/sync/publication/verification/repair/recovery/retention/cache code; AD-17 and related current amendments; stage-4 design and recovery reference.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Trace all filesystem and DB mutations by sync, verify, metadata refresh, prune, purge, repair, recovery, probes and initialization. Include shared catalogs, generation counters and cache temporaries.
2. Assign each resource a target/repository/publication/capacity-domain scope, owner and conflict rule; retain global exclusion wherever evidence is incomplete.
3. Specify one-host target ownership, local process-lifetime locks, producer joining, SQL attempt fencing and a total resource acquisition order.
4. Define supported same-SHA deduplication, current-reference ordering, maintenance pins and initial concurrency budgets; exclude same-repository parallel mutation.
5. Amend contracts/ADRs deliberately and define serial-mode fallback and protected lock-handover prerequisites.

## Acceptance criteria

- Every formerly globally protected mutation has an explicit tested ownership rule.
- The design distinguishes SQL lease expiry from actual filesystem fencing.
- The overlap matrix covers sync/verify/prune/purge/repair/GC, not only two downloads.
- No narrower lock is enabled by this specification-only package.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update architecture/invariants and ownership ADRs; create a focused human technical reference only if needed. Preserve the old single-writer rationale and describe the selected narrower guarantees precisely.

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
| Unit | Add table-driven resource-scope/conflict expectations and invalid ownership-order cases. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Instrument existing serial fixtures to prove which resources each command actually touches. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Review the operator enable/drain/fallback journeys against the exact executor lifecycle, with no production changes. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
