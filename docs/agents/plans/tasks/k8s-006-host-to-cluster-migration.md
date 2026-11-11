# K8S-006: Rehearse host migration and cross-platform rollback barriers

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 5: Kubernetes deployment](../2026-11-10-plan-kubernetes-deployment.md) |
| Depends on | [K8S-005](k8s-005-cluster-operations.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Transfer ownership from the existing host to Kubernetes without moving artifacts or running two writers.

## Required context

K8S-003 through K8S-005; migration-and-recovery; current native/rootless drain and protected locks/stores; release/environment restrictions.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement or document checked export/import and final-backup metadata preserving controller, target, publication and job identities across platforms.
2. Require old admissions/schedules frozen and real API/private/target workers drained before ownership transfer; retain independent host/helper outcome evidence.
3. Start the restored cluster paused, bind exact targets, establish approved NAS writer identities and fresh epoch, then reconcile before enabling admissions.
4. Rehearse failures before/after authority transfer and the return-to-host procedure using current DB state and proven cluster worker termination/fencing.
5. Refuse stale-TOML/binary-only rollback, concurrent old/new executors and attempts to erase unknown state to satisfy preflight.
6. Separate tested disposable migration from a production change request; do not alter the live writer/NAS as part of implementation.

## Acceptance criteria

- The rehearsed transfer preserves all logical/artifact identities and does not require payload copying.
- At no point do both platforms retain active conflicting mutation authority.
- Rollback barriers account for newly admitted jobs and DB schema compatibility.
- Operator steps have concrete evidence requirements and safe stop conditions.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Write the human migration/downgrade section with checkpoints, expected outcomes and stop conditions. Keep it separate from initial install and do not delete supported host deployment guides.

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
| Unit | Test export/import identity/compatibility metadata and invalid transfer prerequisites. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run host-profile-to-cluster migration fixtures with interruptions around final backup, authority selection and reconciliation. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Execute the documented migration and aborted-migration/return procedure in owned native/rootless and cluster environments; verify actual owner exclusion. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
