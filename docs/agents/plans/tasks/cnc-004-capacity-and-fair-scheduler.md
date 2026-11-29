# CNC-004: Add bounded concurrency and shared capacity reservations

| Field | Value |
| --- | --- |
| Status | active |
| Plan | [Stage 4: Controlled concurrency](../2026-11-10-plan-controlled-concurrency.md) |
| Depends on | [CNC-003](cnc-003-scoped-ownership.md) |
| Owner | Stage 4 capacity and fair scheduling, Astra with ultra reasoning |

## Outcome

Schedule unrelated work concurrently without overcommitting workers or storage.

## Required context

CNC-003; durable scheduler/jobs, target capacity-domain metadata, current sizing/free-space/copy-mode policies and progress accounting.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement durable fair selection across targets/repositories with configurable total job/file-transfer/hash budgets and conservative defaults.
2. Reserve remaining estimated capacity transactionally in a validated shared capacity domain; account for concurrent downloads, staging/copy publication and safety reserves.
3. Treat unknown target independence conservatively and expose an advanced operator binding only when automatic proof is unavailable. Never double-count free space across alias exports.
4. Recheck live capacity before allocation/publication and handle underestimated sizes/external consumption with safe pause/refusal, not partial publication.
5. Recover reservations on restart only after attempt/effect reconciliation; resize/release idempotently and retain ambiguous reservations until ownership is safe.
6. Record queue reasons and metrics without making high-frequency progress contend with admission excessively.

## Acceptance criteria

- Two unrelated jobs can execute concurrently within explicit aggregate budgets.
- Concurrent admissions cannot each spend the same free capacity, including shared-quota targets.
- Large jobs do not permanently starve eligible small/unrelated jobs under the documented fairness policy.
- Disk pressure and reservation uncertainty fail safely and keep reads responsive.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update concurrency/capacity configuration and operator tuning guidance with conservative examples and logical-versus-physical-byte caveats. Do not require users to configure scheduling internals for ordinary Sync.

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
| Unit | Test fairness, budgets, capacity-domain arithmetic, estimate error and reservation state transitions. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Race real DB admissions/reservation updates while simulating external capacity use, restart and copy-mode allocations. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Run multiple fixture syncs with bounded worker totals; verify actual overlap, queued capacity reasons and safe behavior near space limits. | not_run | Planning-only bundle; owned validation only, not production authorization. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | not_run | Must accompany the behavior change. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | not_run | Record actual command, tree identity, date and outcome. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated after the CNC-003 package gate. Preserve the original archive and target owners across delegated execution. Begin with the selected-writer admission transaction, durable fairness and capacity reservations. Qualify physical overlap in the owned fixture after the crash, conflict and maintenance prerequisites pass. The parked diagnostic broker retains its original custody.

## Completion evidence

None. Before marking completed, record the final relevant source/tree identity,
acceptance outcomes, exact unit/integration/functional/gate commands, human-document
dispositions, remaining separately authorized operator actions and commit or explicit
uncommitted-delivery state. Update the existing selector/progress handoff as required
without duplicating task status into a second tracker.
