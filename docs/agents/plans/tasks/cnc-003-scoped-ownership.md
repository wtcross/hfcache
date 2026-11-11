# CNC-003: Implement scoped conflict ownership and safe claim recovery

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 4: Controlled concurrency](../2026-11-10-plan-controlled-concurrency.md) |
| Depends on | [CNC-002](cnc-002-isolated-execution-contexts.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Coordinate target/repository mutation without using an expired lease as a substitute for stopping a writer.

## Required context

CNC-001/002; local lock implementation, target executor lifecycle, durable attempts and restore epoch rules.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement target-owner and repository-mutation guards with a documented acquisition order and cross-process local ownership outside NFS.
2. Bind durable claims to job/item/attempt/epoch and target identity; enforce resolved-SHA active deduplication and conflict rules before side effects.
3. Require joined/terminated owned producers or stronger actual fencing before releasing scopes or reassigning conflicting work; preserve uncertain holds.
4. Reject stale completion/progress/publication requests and revalidate ownership at effect boundaries. Do not perform network/file I/O inside SQL claim transactions.
5. Add a protected transition mode so old global-lock executors and new scoped executors cannot run concurrently; preserve existing lock inodes during handover.
6. Keep unsupported broad maintenance scopes globally/target-excluded rather than approximate safety.

## Acceptance criteria

- Same target/repository mutation is exclusive across processes, including different branch aliases and SHAs.
- Independent scopes can be claimed without retaining a long DB transaction.
- Lost-heartbeat and stale-worker tests cannot produce two active conflicting publishers.
- Mixed legacy/scoped execution is refused until a proven drain/transition.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update ownership/recovery and transition instructions with proof requirements. Remove wording that treats timeout or observer stop as executor termination, wherever it remains.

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
| Unit | Test scope normalization, lock ordering, epoch rejection and duplicate/conflicting claims. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run real-process contention, crash, delayed callback and producer-survival tests with actual local guards. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Pause an owned worker, expire its heartbeat and verify replacement refuses until termination/fencing proof; inspect a clear job wait reason. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
