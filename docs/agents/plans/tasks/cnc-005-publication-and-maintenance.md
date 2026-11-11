# CNC-005: Serialize publication and coordinate maintenance safely

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 4: Controlled concurrency](../2026-11-10-plan-controlled-concurrency.md) |
| Depends on | [CNC-004](cnc-004-capacity-and-fair-scheduler.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Keep publication, current references and deletion correct while unrelated transfers overlap.

## Required context

CNC-001 through CNC-004; publication generation/reference code, retention/repair/GC/verification and stage-2 external-effect recovery bridge.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement the short target publication authority with immutable generation allocation and expected-reference/version checks; no download/hash work is held under its commit guard.
2. Prevent stale/older attempts from replacing newer intended current state and deduplicate identical resolved revisions without suppressing required verification/publication identity.
3. Add exact-publication active-use pins and maintenance exclusions so prune/purge/repair/GC cannot delete active staging/cache/publications or violate existing repair grace rules.
4. Preserve full snapshot verification and target-local atomic publication ordering; commit SQL outcome only after exact effect evidence and retain recovery checkpoints.
5. Make verification/report/catalog updates safe under concurrent unrelated publication; remove legacy global JSON merge races or keep explicit serialization.
6. Test broad maintenance with multiple active producers and cancellation/drain without relaxing unexplained-evidence preservation.

## Acceptance criteria

- Overlapping independent transfers cannot corrupt current refs, generations or manifest identity.
- Retention/repair/GC cannot reclaim resources still owned by active attempts or protected consumers.
- All database/filesystem crash windows retain deterministic reconciliation or an explicit scoped hold.
- Lock duration excludes long transfer/hash work and remains observable.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update publication/retention/recovery contracts and maintenance task guides with changed waiting behavior. Preserve deletion warnings and consumer-copy guarantees in their canonical human locations.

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
| Unit | Test expected-reference checks, generation uniqueness, pins, maintenance conflict rules and stale finalization. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Inject crashes around publication/ref/SQL commits while unrelated jobs run and maintenance competes. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Run actual disposable NFS concurrent sync/verify/prune/repair scenarios and independently verify completed consumer copies. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
