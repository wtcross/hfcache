# DBJ-008: Replace routine original-job and configuration ceremony

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-007](dbj-007-cutover-and-backups.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Expose simple persistent Library/Settings/Jobs workflows backed by the new authority.

## Required context

DBJ-002 through DBJ-007; `web/src/configuration/`, `web/src/operations/`, session/operation registry and history views; generated API/wire contracts and existing attribution notices.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement resource-level library/tag editing with Save/Save and sync, clear conflicts and preserved unsaved edits; remove obsolete normal validation/preview/install steps for database-owned fields.
2. Show server-owned job list/detail/progress and supported Retry/Cancel actions using one public job identity. Refresh/new sessions obtain server history, not a browser execution ledger.
3. Remove durable-localStorage prerequisites and original-handle import from normal submission/reconnect. Keep idempotency/recent-job reconciliation for lost acknowledgements and scoped busy/coalescing responses.
4. Preserve legacy unknown jobs and protected host outcomes in an advanced historical view, with no invented success, inferred replay authorization or gratuitous global block.
5. Update strict generated contracts, session fencing, accessibility and mobile behavior. Retain licensing/attribution for any adapted recovery code that remains.
6. Avoid false certainty: a missing response can show checking server state; a genuine unresolved effect can show Needs attention with one contextual next action.

## Acceptance criteria

- A user can save intent and follow accepted work from a fresh session with local storage disabled.
- Ordinary job/configuration flows never ask users to distinguish receipt, request, domain-run and original-key identities.
- Existing destructive confirmations and permission checks remain effective.
- Legacy data remains inspectable and is never silently treated as a resumable modern job.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Rewrite normal configuration/jobs guides around tasks and outcomes. Consolidate original-request manuals into only the advanced compatibility material still needed; repair links and preserve real safety constraints.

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
| Unit | Test UI stores, resource version conflicts, missing storage, reconnect/late responses and supported action states. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run production UI against real DB-backed configuration/jobs APIs and inspect legacy-history fixtures. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Exercise save/sync/close/reopen/retry with localStorage throwing or unavailable, plus keyboard/mobile/zoom/accessibility cases. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
