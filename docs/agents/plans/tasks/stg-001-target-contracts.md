# STG-001: Define target identity, lifecycle and compatibility

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [DBJ-010](dbj-010-state-stage-acceptance.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Specify what a storage target means across configuration, jobs, metadata and consumers.

## Required context

DBJ-010; `paths.py`, storage preflight and sentinel models; `docs/storage-requirements.md`, `docs/consumers.md`, configuration/security/schema contracts; current provider/helper boundaries.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Inventory every singleton archive-root/UUID assumption in services, DTOs, caches, reports, worker messages, clients and UI routes.
2. Define target ID/spec version, expected archive UUID, binding, lifecycle, desired/default state and per-target observed health; distinguish controller and target identity.
3. Define placements and admitted target snapshots, old-copy retention and legacy v1 behavior pinned to the original adopted target.
4. Specify approved-share registration and explicit new-empty-target initialization separately from NAS provisioning; retain mount/sentinel and whole-library trust requirements.
5. Allocate ADR/contract amendments for target-local layouts and provider privilege without relaxing global mutation exclusion.

## Acceptance criteria

- Every singleton assumption has an explicit migration or compatibility disposition.
- Target rename/default changes cannot change publication or admitted job identity.
- Existing versus new-empty root handling and retired-target semantics are unambiguous.
- User tasks remain register/select/sync, with implementation details progressively disclosed.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update architecture/configuration/storage/consumer contracts and the planned Storage targets human guide structure. Inventory misleading singleton documentation before editing it.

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
| Unit | Add identity/lifecycle/DTO negative fixtures including wrong UUID, duplicate names, invalid bindings and ambiguous legacy scope. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Map real legacy database/archive fixtures into one adopted target and check unchanged identity digests. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Walk two-target registration and destination-change user scenarios with precise no-move/no-delete expected results. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
