# STG-006: Add Storage targets and destination selection to the UI

| Field | Value |
| --- | --- |
| Status | active |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [STG-005](stg-005-target-qualified-reads.md) |
| Owner | Stage 3 implementation |

## Outcome

Allow straightforward share management and destination choice without presenting mount internals as normal library work.

## Required context

STG-002 through STG-005; web administration/configuration/library/job components and generated wire contracts; documentation-maintenance.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Add an administrator Storage targets view with name, approved NFS server/export, observed status and explicit Test/Adopt or Initialize-new actions as authorized.
2. Use asynchronous provider/job outcomes with clear pending/ready/unavailable feedback; saving a definition must not freeze the browser while NFS is slow.
3. Add one defaulted Storage destination selector to Add/Edit library entry. Show actual retained copies separately and explain that changing intent does not move/delete them.
4. Handle target disable/retire/drain conflicts with one contextual action and preserve accepted job scope. Keep diagnostics and advanced mount/capacity details in disclosures.
5. Preserve accessibility, auth/session fencing, exact numeric status and no hidden mutation on navigation. Do not add tags/categories or replication-policy complexity.

## Acceptance criteria

- A user can register an approved share and direct a model/dataset to it without editing TOML.
- Destination changes have clear non-destructive meaning and no silent copy/delete operation.
- Slow/unavailable targets are understandable without disabling unrelated library use.
- The normal workflow works against the real provider/API, not only mocked form states.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Create/update Storage targets user tasks and web configuration/admin/library guides with matching labels and tested examples. Move low-level mount details into linked operator reference sections.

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
| Unit | Test form/state validation, action eligibility, lifecycle conflicts and late/session-invalid responses. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run components and real API/provider fixture integration for registration and library destination edits. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Run built-browser register/test/select/sync/inspect/disable journeys with two owned targets, including accessibility and outage cases. | not_run | Planning-only bundle; owned validation only, not production authorization. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | not_run | Must accompany the behavior change. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | not_run | Record actual command, tree identity, date and outcome. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

STG-005 completed on `d65855ac`. Extend the existing Administration and
database Library workflows. The UI reads the approved binding list and
uses optimistic version checks for destination changes. Sync and Plan must
bind the saved version and destination at admission. Test/Adopt and any
eligible new initialization are independent explicit actions. Qualify the
built UI through the enrolled provider, actual worker and two owned targets.
Use separate receipts for the normal installed journey and the source
browser fixture. Protect the original archive and original-only reader.

## Completion evidence

None. Before marking completed, record the final relevant source/tree identity,
acceptance outcomes, exact unit/integration/functional/gate commands, human-document
dispositions, remaining separately authorized operator actions and commit or explicit
uncommitted-delivery state. Update the existing selector/progress handoff as required
without duplicating task status into a second tracker.
