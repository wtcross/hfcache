# DBJ-009: Prove durable-state failure and compatibility behavior

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-008](dbj-008-simple-job-and-config-ui.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Validate the new owner under crashes, duplicate delivery, damaged state and browser-independent observation.

## Required context

All preceding DBJ tasks; testing-and-acceptance and recovery references; legacy adversarial operation tests; current strict wire/functional tooling.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Run a checkpoint-complete fault suite covering atomic admission, lost responses, worker claims, publication/SQL gaps, helper outcomes and cancellation races.
2. Exercise duplicate/out-of-order worker reports, wrong epochs, policy edits after admission, same-ref/different-SHA jobs and old-key namespace requests.
3. Verify DB-full/lock/backpressure/corruption handling, bounded events/history, authentication changes, secret redaction and safe failure when authoritative state is missing.
4. Run migration, mixed-client, explicit downgrade refusal and skewed restore drills. Verify old schedulers cannot revive accepted work.
5. Recheck stage-1 read latency and zero-NFS read behavior under real progress/configuration write pressure; retain measured regressions and fix them.
6. Test normal workflows with no browser storage and an entirely new browser session rather than only state-store mocks.

## Acceptance criteria

- The new durable guarantees have actual process/transaction-boundary evidence, not just unit mocks.
- No fault path duplicates conflicting publication authority or loses an acknowledged accepted specification.
- Legacy compatibility is explicit and missing history remains unknown.
- Read responsiveness and human documentation remain valid under job progress load.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update tested failure symptoms and recovery guidance as results refine behavior. Keep raw traces in agent/test artifacts; human docs state supported guarantees and limitations, not a list of passed packages.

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
| Unit | Run exhaustive relevant state transitions and malicious/invalid worker/HTTP payload cases. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run real multiprocess crash/restore/duplicate-delivery suites and indexed-read regression benchmarks. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Run the real API/Caddy browser/CLI acceptance journeys with reconnects, lost responses and disabled browser storage. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
