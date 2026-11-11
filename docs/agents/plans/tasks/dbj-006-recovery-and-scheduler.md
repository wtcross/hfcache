# DBJ-006: Implement safe job recovery, retry and schedules

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-005](dbj-005-progress-events.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Recover supported interrupted work on the server without falsely replaying uncertain effects.

## Required context

DBJ-004/005; existing transaction journals/publication/reference routines; `docs/recovery.md`, job recovery and schedule/host contracts; migration-and-recovery crash matrix.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement the prepared-publication and SQL-finalization bridge using exact target/publication/manifest/reference evidence. Retain existing filesystem checkpoints where they prove external effects.
2. Reconcile startup/worker loss into completed bookkeeping, a safe new attempt or scoped Needs attention. Unknown effects cannot be guessed away; timeout/lease expiry cannot fence storage.
3. Add bounded retries for explicitly idempotent failures and Retry failed items with original resolved SHA. A new latest-ref sync is a separate user intention.
4. Implement queued cancellation and only proven cooperative running cancellation boundaries; report cancellation requested until the worker is actually stopped/safe.
5. Store schedules as desired state with due-run uniqueness, explicit time zone, DST/misfire policy and pause state. Initial imports remain disabled; no duplicate systemd/application schedules.
6. Keep maintenance/host effects classified by actual evidence. Do not infer helper installation or deletion rollback from a failed API response.

## Acceptance criteria

- Every crash-matrix window has a deterministic safe recovery outcome or explicit scoped hold.
- Retry cannot change the intended revision, expand scope or launch a second unfenced publisher.
- Cancellation never claims termination before proof.
- Schedule restart/misfire/DST behavior does not duplicate an intended firing or enable previously disabled calendars.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update jobs/operations/recovery/scheduling task guides with supported retry and cancellation behavior. Retain exceptional ambiguity procedures in linked advanced sections and supersede obsolete non-resuming rules explicitly.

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
| Unit | Test recovery/cancel/retry state machines and deterministic scheduler/DST/misfire calculations. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Inject process crashes at publication/admission checkpoints; restart and prove exact effect adoption or preservation, not blind replay. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Use real fixture jobs to exercise retry, queued cancellation, controller restart and disabled imported schedules through public interfaces. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
