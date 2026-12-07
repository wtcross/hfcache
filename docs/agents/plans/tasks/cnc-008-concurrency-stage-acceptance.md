# CNC-008: Close stage 4 and validate serialized fallback

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 4: Controlled concurrency](../2026-11-10-plan-controlled-concurrency.md) |
| Depends on | [CNC-007](cnc-007-concurrency-ux.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Accept controlled overlap with complete ownership evidence and up-to-date operating guidance.

## Required context

All CNC tasks; stage acceptance/rollback; current workflow/release/environment policy and documentation-maintenance.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Run final strict web/build gate plus the required conflict, fault, NFS and performance acceptance against the final tree.
2. Rehearse concurrent-to-serialized fallback after proven worker drain; preserve state, bindings, reservations and original lock evidence.
3. Review human enable/tune/observe/wait/drain/recover workflows and consolidate superseded global-lock text only where its replacement is implemented.
4. Record supported topology and measured limits, separating source/disposable-environment acceptance from production enablement.
5. Complete task/plan evidence, clear active selection and leave stage 5 draft. Do not deploy, broaden NAS host permissions or start a second host writer.
6. On the final installed artifacts qualify authenticated mounted-before-validation
   recovery, durable disposition, independent absence and a fresh reservation.
   Review the separately authorized disposition evidence for any legacy held case
   before reusing its targets.

## Acceptance criteria

- All stage-4 safety and useful-overlap acceptance has evidence, with no implicit multi-host claim.
- Required strict/source/owned tests pass and serial fallback retains data/history correctly.
- Human documentation is consistent about limits, fencing and actual side effects.
- Production enablement and Kubernetes remain separately authorized work.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Finish the human documentation disposition and navigation review. Preserve historical single-writer rationale in amended ADRs and keep all agent execution/provenance records intact.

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
| Unit | Rerun final lock/conflict/compatibility/document-contract regressions. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run final concurrency-to-serial transition and restart/restore suites. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Run `scripts/check.sh --require-web --with-build`, required NFS/drain drills and read-performance acceptance. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
