# CNC-006: Stress conflict, capacity and stale-worker failure paths

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 4: Controlled concurrency](../2026-11-10-plan-controlled-concurrency.md) |
| Depends on | [CNC-005](cnc-005-publication-and-maintenance.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Produce evidence that useful overlap does not trade away archive safety or read latency.

## Required context

All preceding CNC tasks; testing/acceptance, conflict matrix and target/NFS fixture procedures.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Exercise the full pairwise workload matrix across same/different target/repository/revision, including aliases resolving to one SHA and shared capacity domains.
2. Inject worker/controller crashes, duplicated messages, expired leases with live producers, delayed publication callbacks and blocked NFS.
3. Stress capacity estimates, copy mode, cache reuse, cancellation and maintenance while measuring actual active-resource peaks and fairness.
4. Verify no current-reference regression, partial publication, incorrect verification inheritance or deletion beneath a pin occurs.
5. Repeat stage-1 read latency/isolation benchmarks under configured concurrent transfers and progress rates; retain performance and failure evidence.
6. Distinguish single-host process fencing from future Kubernetes node fencing; do not extrapolate a local-lock test into a multi-host claim.
7. Exercise recovery progress after mount-helper retirement under lost replies and
   concurrent admission. Demonstrate exclusion during an uncertain validation launch
   or failed withdrawal and successor admission after qualified physical retirement.

## Acceptance criteria

- Independent jobs have measured overlapping execution intervals; conflicting jobs do not.
- Every dangerous failure preserves a single effect owner or a safe scoped stop.
- Capacity/worker budgets remain bounded under races and restart.
- Read targets and completed consumer verification remain correct under load.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update performance, queue-reason and failure recovery documentation from actual results. Keep raw stress logs in test/agent artifacts and clearly state the supported single-host ownership limit.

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
| Unit | Run randomized/reproducibly seeded conflict/state tests and exact failure classifications. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run real-process fault, reservation and publication suites with multiple owned jobs. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Run required disposable NFS workload combinations plus real browser/API observation and large-read benchmarks. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
