# DBJ-005: Persist progress and resumable observation

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-004](dbj-004-worker-protocol.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Expose useful real progress and reliable reconnects without making event streams authoritative job outcomes.

## Required context

DBJ-004; command progress/reporting hooks; current browser observer/state code; Caddy proxy routes; job/read contracts.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Capture supported phase, transferred/verified bytes, known totals, item progress and worker heartbeat; represent unknown totals explicitly and distinguish transfer from verification work.
2. Coalesce high-frequency measurements under a documented bounded budget while persisting phase/terminal transitions immediately; preserve exact byte integers and monotonic per-attempt counters.
3. Add sequenced REST server-sent events with durable event IDs, bounded retention, explicit gap/resnapshot behavior, authentication and polling fallback.
4. Never hold a SQL transaction for an open stream. Bound connections and protect the write queue from slow readers; document Caddy streaming configuration only where needed.
5. Reconnect by fetching authoritative job state plus missed events. Final status comes from the committed result, not an elapsed-time percentage or a progress message.
6. Keep event observation outside MCP; its fourteen metadata tools remain read-only and do not gain job-control capabilities.

## Acceptance criteria

- Progress reflects actual supported measurements and never invents completion percentages.
- Reload/reconnect can resume observation or resnapshot after an event gap without resubmission.
- Slow/disconnected clients cannot block job commits or retain DB transactions indefinitely.
- Polling and event paths converge on the same authoritative job state.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update Jobs/API/client/proxy guidance with progress meanings, reconnect and streaming limits. Keep event IDs and attempt diagnostics in the advanced reference.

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
| Unit | Test counters, unknown totals, event ordering/gaps, coalescing and overflow/precision handling. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run concurrent real progress writes and bounded event/poll readers; interrupt the connection and expire event prefixes. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Follow a job through Caddy from a fresh browser/CLI session and verify phase progress, gap recovery and no automatic repeated POST. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
