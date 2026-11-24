# STG-005: Expose storage-qualified metadata and consumer locators

| Field | Value |
| --- | --- |
| Status | active |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [STG-004](stg-004-target-aware-execution.md) |
| Owner | Stage 3 implementation |

## Outcome

Present a unified library while preserving exactly where each publication exists.

## Required context

STG-002/004; indexed query services, REST/MCP read contracts, API-backed reader client and consumer examples; `docs/consumers.md`, discovery/API/MCP references.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Add target/placement filters and summaries to the versioned library/detail/read contract while keeping one repository identity and exact per-target publications.
2. Return consumer locators with explicit target/export identity and relative publication paths; never infer a target from display name or return credential-bearing mount data.
3. Keep healthy-target metadata available when another collector/provider is unavailable, with per-target freshness and coverage rather than one global empty/error projection.
4. Preserve the fourteen MCP tool names and read-only scope; add validated target selection only through the reviewed read-schema compatibility path.
5. Regenerate strict clients/wire models and refuse ambiguous unsupported legacy actions. Do not convert target selection into a per-target authorization claim.

## Acceptance criteria

- Same repository/SHA on two targets has distinct correct locators, integrity and availability observations.
- Target filtering cannot accidentally mix bytes/verification from another publication.
- One unavailable target does not invalidate all healthy-target data or hide its own last-known rows.
- Legacy default behavior is explicit and cannot silently follow an edited default target.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update consumers, API/MCP/discovery and library detail guides. Clearly separate metadata service entitlement from the server-enforced read-only export requirements.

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
| Unit | Test target filtering/joins, locator validation, coverage aggregation, exact identity and compatibility negatives. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run REST/CLI/MCP parity and export-locator tests against a two-target database with one unavailable source. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Use independent consumer-copy verification against each owned target export and inspect corresponding browser/API/MCP metadata. | not_run | Planning-only bundle; owned validation only, not production authorization. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | not_run | Must accompany the behavior change. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | not_run | Record actual command, tree identity, date and outcome. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

STG-004 completed on `a7122b92`. The qualified profile will select the
original and managed catalog generations inside the same SQLite snapshot.
Collection retains the single source slot. Public locators bind the stable
target, archive UUID, publication ID and export-relative paths. The original
unqualified reader remains pinned to its adopted archive.

## Completion evidence

None. Before marking completed, record the final relevant source/tree identity,
acceptance outcomes, exact unit/integration/functional/gate commands, human-document
dispositions, remaining separately authorized operator actions and commit or explicit
uncommitted-delivery state. Update the existing selector/progress handoff as required
without duplicating task status into a second tracker.
