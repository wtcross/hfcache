# DBJ-002: Implement database-owned library configuration

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-001](dbj-001-authority-contracts.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Allow ordinary library changes through transactional resources while retaining privileged deployment boundaries.

## Required context

DBJ-001; stage-1 schema/policy services; `api/configuration.py`, `config.py`, `server_config.py`; existing editable/protected field definitions and tag normalizer.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Promote library intent/tags and supported product settings to authoritative tables with optimistic resource versions, canonical validation and audit entries in the same transaction.
2. Add typed save/update/remove/disable operations; stale versions return a conflict preserving intended edits. No global whole-file byte hash is required for unrelated tag edits.
3. Keep deployment authority/credential paths/endpoint trust protected and out of editable product DTOs. Persist secret references only from approved bootstrap/provider sources.
4. Preserve historical and unmanaged placements and publication evidence when intent is removed or disabled. Save without Hub/NFS contact; Save and sync uses an explicit separately described job admission.
5. Implement import/export as explicit administrative interchange, not a continuously synchronized second TOML owner. Keep compatibility routes bound to the selected authority mode.

## Acceptance criteria

- Tags, enabled state and revision intent save atomically with version/audit records.
- Concurrent edits to independent resources do not unnecessarily conflict; stale edits cannot silently overwrite.
- Saving while Hub/NFS are down succeeds for valid intent and does not imply sync readiness.
- Removing configuration never prunes artifacts or silently alters an accepted job.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update the configuration/API references and web editing task guide with Save versus Sync and conflict recovery. Retire whole-TOML ceremony only for resources actually replaced.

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
| Unit | Test validators, version checks, protected fields, tag semantics and intent/publication separation. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Test concurrent real DB edits, transaction rollback and authority-mode routing with legacy import/export fixtures. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Use the actual API to add/edit/disable/reconfigure entries while storage/network are unavailable; verify outcomes and preserved publications. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
