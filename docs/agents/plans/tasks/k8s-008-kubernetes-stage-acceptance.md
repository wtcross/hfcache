# K8S-008: Close stage 5 and publish a human deployment handoff

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 5: Kubernetes deployment](../2026-11-10-plan-kubernetes-deployment.md) |
| Depends on | [K8S-007](k8s-007-cluster-functional-security.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Accept source and owned-cluster delivery while making site-specific production holds explicit.

## Required context

All K8S tasks; full stage acceptance; current release/workflow policy; documentation-maintenance; sources/version matrix recheck.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Run final strict web/build gate, packaging validation and required owned-cluster functional/security/storage checks on the final relevant artifacts.
2. Confirm image/schema/read/worker compatibility, single DB owner, target fencing assumptions and retained-volume behavior in the release handoff.
3. Perform the human navigation walkthrough: choose profile -> install -> register storage -> sync -> observe -> backup/restore -> recover a node. Keep common tasks linked, not duplicated.
4. Consolidate obsolete duplicate docs only after repairing links/examples/tests; retain native/rootless and legacy-recovery material for still-supported workflows.
5. Record source/owned-cluster acceptance separately from production NAS/CSI/fencing approvals and rollout authorization. Complete stage records and clear selector; do not push images, deploy production or enable calendars.

## Acceptance criteria

- Required source and owned-cluster acceptance is evidenced; any missing prerequisite keeps its task blocked.
- Human docs are current, task-oriented and progressively disclosed, with critical safety warnings at the relevant actions.
- Site-specific production holds and the non-HA availability model are explicit.
- Existing history, provenance, credentials and supported deployment guides remain preserved.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Complete document disposition, links, examples and role-based navigation. Keep agent stage/task status out of human release/deployment guides; record actual release evidence in the appropriate agent/change records.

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
| Unit | Rerun final schema/policy/document-contract and mixed-version negatives. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run final persistence, ownership, migration and release-profile compatibility suites. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Run `scripts/check.sh --require-web --with-build` and the required rendered/real-cluster/Caddy/NFS/CSI functional acceptance. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
