# STG-002: Implement target state and placement resources

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [STG-001](stg-001-target-contracts.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Make named destinations and desired placements durable without conflating them with observed copies.

## Required context

STG-001; stage-1 target-aware schema, DB-owned configuration/audit and job admission; existing library/revision/publication models.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Add authoritative target/spec/health/provider-binding and placement policy resources with optimistic versions and immutable historical IDs.
2. Adopt the original target in a checked migration without changing its sentinel or publication paths. Require one explicit default for new entries while preserving old admitted scopes.
3. Implement create/edit/disable/retire lifecycle with conflict checks for pending jobs, existing placements and active provider operations; no cascading artifact deletion.
4. Capture target/spec versions in jobs and store actual publication placements independently of desired destination.
5. Include capacity-domain metadata for later shared budgeting without adding advanced placement policy to the normal form. Keep legacy clients pinned or fail explicitly.

## Acceptance criteria

- Database migrations preserve every existing publication and command's target meaning.
- Two placements of one revision remain distinct and can be queried without duplicate repository identity.
- Disable/retire respects active references and accepted work; deleting a target row cannot erase history.
- Saving a destination does not perform mount, sync or deletion effects.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update configuration/API/schema references and human destination-change instructions. Describe actual versus desired copies in the Library guide with a small synthetic example.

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
| Unit | Test resource versions, unique IDs/default rules, target lifecycle and non-cascading relationships. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run migration and concurrent target/placement edit tests on real DB fixtures with active/historical jobs. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Use the API to change destination while work is queued and confirm the accepted job remains bound to its original target. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
