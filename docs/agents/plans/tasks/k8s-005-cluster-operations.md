# K8S-005: Implement lifecycle, backup and restore operations

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 5: Kubernetes deployment](../2026-11-10-plan-kubernetes-deployment.md) |
| Depends on | [K8S-004](k8s-004-declarative-packaging.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Provide safe controller/worker restarts and consistent database recovery in the cluster.

## Required context

K8S-002 through K8S-004; DB backup/restore and epoch protocols; executor drain; current diagnostics/security/redaction policies.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement admission pause/drain/readiness and shutdown behavior that tracks actual active workers and does not terminate live publication by an arbitrary short grace period.
2. Expose protected backup creation/status through the database owner or another reviewed consistent mechanism; never schedule a second pod to open the live DB file.
3. Support restore into a paused deployment with schema/identity validation, fresh execution epoch and artifact reconciliation before scheduling.
4. Add observable queue/DB/WAL/checkpoint/provider/target health with bounded logs and no secrets. NFS outage remains target-local rather than a global liveness failure.
5. Test controller restart with workers alive, worker restart with controller alive, DB-full, failed backup, expired event history and CSI attach/detach refusal.
6. Preserve PVCs/PVs and known evidence through failed rollout; do not offer force-delete or forced detach as an automatic repair.

## Acceptance criteria

- Graceful restart drains or safely retains work and never claims a timeout stopped an executor.
- Backups are consistent and sensitive; restore does not replay stale queued effects blindly.
- Cluster observers can distinguish controller, database, provider and target problems.
- Failures preserve state and do not create restart storms or unbounded retries.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update common database operations/recovery plus Kubernetes-specific lifecycle steps. Keep backup credentials/storage handling and node-fencing prerequisites explicit.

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
| Unit | Test probe/health distinctions, shutdown decisions, backup authorization and restore preconditions. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run real cluster restart/backup/restore and volume-refusal scenarios with stateful SQLite and target fixtures. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Follow the human backup/restore and rolling-update runbooks in a disposable deployment while querying jobs/library from fresh clients. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
