# STG-008: Close stage 3 and consolidate single-root guidance

| Field | Value |
| --- | --- |
| Status | active |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [STG-007](stg-007-target-safety-drills.md) |
| Owner | Stage 3 implementation |

## Outcome

Accept usable multi-target management and a clear operator handoff while preserving serialization.

## Required context

All STG tasks; stage acceptance; workflow/release policy; documentation-maintenance and strict gate.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Run the final strict web/build and two-target integration/functional acceptance against the final relevant tree.
2. Confirm every query, job, locator and recovery path has explicit target identity or an intentionally pinned legacy scope.
3. Review the human register-target -> add-entry -> sync -> consume -> disable journey; consolidate misleading single-root examples and repair inbound links/contract tests.
4. Record actual source/disposable-NFS results and separate production adoption holds. Do not mount new production exports or change NAS restrictions from the implementation session.
5. Complete the plan/task evidence, clear active selection and leave stage 4 draft. Preserve the global lock until stage 4 explicitly replaces it.

## Acceptance criteria

- Stage-3 acceptance has observed evidence and the ordinary destination workflow is complete.
- Human documentation clearly separates desired placement, existing copies and live storage health.
- No unsupported concurrent execution or deployment is introduced.
- Required source tests pass and environment-dependent holds are accurately recorded.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Finish the document create/update/consolidate/retire inventory. Keep native/rootless and legacy-default guidance for supported users, and preserve agent/ADR/provenance history.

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
| Unit | Rerun final target identity, compatibility and document-contract regressions. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run final multi-target worker/query/provider and adoption/rollback-barrier suites. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Run `scripts/check.sh --require-web --with-build` and required real two-target user/operator acceptance. | not_run | Planning-only bundle; owned validation only, not production authorization. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | not_run | Must accompany the behavior change. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | not_run | Record actual command, tree identity, date and outcome. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated after [STG-007](stg-007-target-safety-drills.md) in this local commit.
STG-006 at `8e5bbea6` records six successful installed jobs and four independently
verified copies on the two approved NFS targets. Use the final Stage 7 wheel and
matching browser to exercise qualified Cancel/Retry and original-key recovery,
then verify the retained model and dataset locators. Record the actual installed
outcome, ordinary drain, focused checks and documentation review before preparing
the final strict gate. Keep the global job lock and the reviewed stock rootless
profile intact.

## Completion evidence

None. Before marking completed, record the final relevant source/tree identity,
acceptance outcomes, exact unit/integration/functional/gate commands, human-document
dispositions, remaining separately authorized operator actions and commit or explicit
uncommitted-delivery state. Update the existing selector/progress handoff as required
without duplicating task status into a second tracker.
