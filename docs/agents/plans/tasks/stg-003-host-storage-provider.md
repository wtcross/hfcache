# STG-003: Implement constrained current-host storage realization

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [STG-002](stg-002-target-state-and-placements.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Validate and realize approved NFS target bindings without giving the HTTP process arbitrary mount authority.

## Required context

STG-001/002; existing protected helper/protocol/host authorization; `docs/agents/environment.md`, containers/deployment/storage requirements; provider interface design.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement typed asynchronous provider operations for approved target sources and deterministic managed mount locations, with idempotent spec-version binding and protected deployment allowlists.
2. Enforce safe NFS options/source grammar, no shell injection/arbitrary paths and no credentials in ordinary DB/UI payloads. Preserve native/rootless/read-only profile restrictions.
3. Inspect host-visible mount identity and expected sentinel before adoption; detect alias/overlapping roots. A missing/wrong mount never falls back to local storage.
4. Probe required hardlink/rename/fsync/reference semantics only through explicit authorized target validation actions; retain explicit copy mode rather than silently selecting it.
5. Separate new-empty initialization from adoption, require confirmation and use existing transactional initialization code. Never initialize an unexplained existing root.
6. Isolate bounded provider work from request capacity and retain evidence for blocked mount operations; do not falsely claim hard-mounted I/O ended when a deadline expired.

## Acceptance criteria

- An approved source can become Ready through the provider with recorded exact binding and observed checks.
- Arbitrary server/export/path/options, wrong identities and local-directory fallbacks are refused.
- Privileged effects are auditable/idempotent and do not weaken confinement to pass tests.
- A blocked provider leaves the rest of the API usable with an honest pending/unavailable state.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Write the human approved-share registration/validation runbook and provider security reference. Include clear prerequisites and do not present NAS-side provisioning as an hfcache feature.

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
| Unit | Test source/option/path validation, policy allowlists, operation idempotency and host-mode refusal. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Use isolated helper/provider fixtures for native/rootless bindings and restart/error behavior; real NFS semantics require a separate disposable fixture. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Register and validate two authorized disposable NFS exports through the API/provider; prove wrong sentinel, read-only export and missing mount refusals. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
