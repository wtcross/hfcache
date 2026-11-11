# CNC-007: Expose simple concurrency controls and queue explanations

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 4: Controlled concurrency](../2026-11-10-plan-controlled-concurrency.md) |
| Depends on | [CNC-006](cnc-006-concurrency-adversarial.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Make controlled concurrency understandable without adding routine coordination ceremony.

## Required context

CNC-004 through CNC-006; job/configuration APIs, web Jobs/Settings/Library state and strict wire generation.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Expose a small supported set of aggregate concurrency/resource settings with safe defaults and clear validation; hide specialized capacity bindings in advanced operator settings.
2. Show concrete waiting reasons and actual per-job progress, not raw lock names, epochs or ambiguous Busy messages alone.
3. Keep Retry/Cancel/priority actions within existing ownership and capacity rules; a UI action cannot force takeover or deletion.
4. Show global serialization fallback as a deliberate operational mode with required drain semantics, not a button that kills workers implicitly.
5. Update API/client/browser contracts and keep summary reads bounded under frequent job events; preserve accessibility/session invalidation.

## Acceptance criteria

- Ordinary Sync needs no lock/lease decisions from the user.
- Queued jobs explain repository conflict, target outage or space pressure truthfully.
- UI settings cannot exceed validated backend resource budgets or bypass ownership.
- The serial fallback has explicit safe prerequisites and no hidden destructive effect.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update normal job and operator tuning guides with matching labels and simple examples. Link to deeper ownership/capacity references instead of copying the conflict matrix into the main UI guide.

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
| Unit | Test setting bounds, queue reason mapping and action eligibility/state transitions. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run real API/browser state integration under multiple queued/running jobs and fallback/drain conflicts. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Exercise built UI concurrency/queue/retry/cancel workflows with keyboard/mobile/accessibility coverage during concurrent fixture jobs. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
