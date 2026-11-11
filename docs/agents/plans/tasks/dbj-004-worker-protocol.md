# DBJ-004: Implement claimed attempts and typed worker coordination

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-003](dbj-003-durable-admission.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Execute committed work through a bounded worker protocol while preserving one active archive workflow.

## Required context

DBJ-003; `services/commands.py`, `api/runner.py`, private verifier/executor boundaries, current command locks; architecture C2/C6/C7/C10.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Add short transactional claims with attempt identity, monotonic ownership epoch, heartbeat and lease fields. Retain global mutation exclusion and initial active-work limit of one.
2. Define authenticated internal messages for claim, progress, phase checkpoint, outcome and drain. Bind every message to controller/target/job/item/attempt/epoch and reject stale or out-of-order updates.
3. Move command execution behind the worker seam while reusing existing domain algorithms, preflight and private verifier isolation; workers never open SQL directly.
4. Resolve moving references to exact SHAs once, persist the result before transfer and use the same resolved scope for retries. Freeze admitted configuration rather than reading silently changed intent.
5. Implement bounded command/event payloads, backpressure and worker reconnect without accepting arbitrary commands, executable plans, endpoints or paths.
6. Treat expired lease as suspicion, not permission to replace an NFS writer. Claim recovery requires known termination or the existing exact ownership reconciliation.

## Acceptance criteria

- Restarted controllers discover committed queued work and reconcile active attempts without recreating legacy callables.
- Duplicate/stale worker messages cannot alter another attempt or regress a completed job.
- No job runs outside the existing archive ownership/preflight boundary.
- Worker and public REST/MCP/Hub credentials remain distinct.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update human architecture/security/server deployment references and the jobs troubleshooting section. Explain controller versus executor health without exposing internal protocol steps in ordinary user instructions.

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
| Unit | Test protocol DTOs, tokens/epochs, claim transitions, resolved-SHA persistence and allowed command vocabulary. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run real controller/worker processes with interrupted connections, duplicate delivery and controller restart; verify global serialization. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Submit real fixture sync/verify work through the API and restart observers/controllers at safe boundaries; confirm stable job identity and exact scope. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
