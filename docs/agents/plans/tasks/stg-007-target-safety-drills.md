# STG-007: Validate multi-target isolation and migration safety

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [STG-006](stg-006-storage-ui.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Prove target identity, source isolation and non-destructive lifecycle behavior across storage failures.

## Required context

All preceding STG tasks; target migration/rollback and testing references; storage/export security contracts.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Run an explicit overlap/alias matrix: same export via two names, reused sentinel UUID, nested roots, wrong mount and separate exports sharing capacity.
2. Inject outage/remount/permission/probe failures during registration, queued admission, execution and consumer reads; preserve last-known metadata without authorizing writes.
3. Rehearse default-target adoption and rollback barriers with unchanged manifest/sentinel digests; confirm new target records cannot be erased to make an old binary appear compatible.
4. Verify consumer writes fail at the actual disposable NFS server and no helper or browser can bypass expected storage identity.
5. Recheck SQL read latency and bounded collector/provider resources under a failing target. Keep source fixtures and real NFS evidence separately labeled.

## Acceptance criteria

- No alias or lifecycle race grants two owners or writes to an unintended root.
- No outage removes data, invents verification or stalls all metadata queries.
- Adoption preserves exact legacy identities and rollback refuses unsafe singleton assumptions.
- Real NFS enforcement claims are backed by authorized server/client evidence, not local mocks.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update storage troubleshooting, adoption/disable procedures and capacity caveats based on actual drills. Retain operator warnings next to actions rather than hiding them behind a generic reference link.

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
| Unit | Run target normalization, identity/lifecycle and negative-provider authorization suites. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run two-target migration/remount/failure suites and indexed-query isolation tests. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Run approved disposable NFS consumer/provider drills and real browser/API workflows; record unavailable prerequisites as blockers for the relevant claims. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
