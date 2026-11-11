# DBJ-003: Implement transactional job admission and idempotency

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-002](dbj-002-authoritative-configuration.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Make acknowledgement mean a complete, durable and recoverable job exists.

## Required context

DBJ-001/002; legacy operation receipt/idempotency tests; current principals/route normalization; SQLite ownership service; `docs/api.md` and job contract.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Add jobs, job_items, immutable command specifications, admission bindings, events and compact terminal-history/tombstone records with schema/version validation.
2. Atomically persist authorized intent, relevant configuration/target versions, idempotency digest, public job ID and initial event before returning acceptance.
3. Implement same-key/same-body lookup, same-key/conflicting-body refusal, safe active-work coalescing and finite admission capacity without evicting unresolved bindings.
4. Keep read/list/detail/history queries indexed and distinguish principal attribution, whole-library reader visibility and secret-free audit data.
5. Define retention separately for verbose events, terminal summaries and idempotency/legacy fences. A missing historical key cannot become an implicit fresh admission.
6. Do not implement a second in-memory authoritative queue or depend on an external message broker; runnable state is selected from committed records.

## Acceptance criteria

- A crash before commit creates no acknowledged job; a crash after commit/lost response returns the same job on retry.
- No replayable job contains tokens, arbitrary local paths or unapproved execution authority.
- Admission survives restart and does not depend on a Python callable retained in RAM.
- History expiration cannot resurrect a previously closed submission identity.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update API/CLI/job references with durable acceptance, idempotency and retention semantics. Explain normal duplicate handling without requiring users to manage raw tracking keys.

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
| Unit | Test canonical digests, uniqueness, authority snapshots, malformed specs, retention and state transitions. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Inject failures around each admission transaction boundary; restart real DB-backed services and race duplicate submissions. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Submit identical/conflicting requests through authenticated REST and API-backed CLI, lose acknowledgements and verify stable job identity. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
