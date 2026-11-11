# K8S-002: Implement Kubernetes executor lifecycle behind existing interfaces

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 5: Kubernetes deployment](../2026-11-10-plan-kubernetes-deployment.md) |
| Depends on | [K8S-001](k8s-001-deployment-contract.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Map durable hfcache work to managed target workloads without moving job authority into Kubernetes objects.

## Required context

K8S-001; typed worker/provider interfaces, stage-4 target ownership, controller epoch/claim logic and current container images.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement a narrowly scoped Kubernetes executor provider using fixed reviewed target-owner templates and stable target/controller labels plus immutable workload identity.
2. Reconcile desired workloads idempotently with database records; duplicate starts/retries must pass application claim/epoch/target ownership checks before effects.
3. Bind images/config/credentials/volumes to the admitted deployment specification; reject caller-selected arbitrary pod specs, images, commands, host paths or service accounts.
4. Implement graceful admission pause, process drain, rollout and worker reconnect while preserving publication/checkpoint semantics. Pod disappearance is not terminal job success.
5. Keep actual job/item/attempt scheduling in hfcache, not a Kubernetes Job status or TTL controller; avoid one Kubernetes object per progress update.
6. Ensure the core worker/API logic remains usable on native/rootless profiles without importing cluster dependencies into base reader installations.

## Acceptance criteria

- A managed target workload can execute existing jobs with unchanged public semantics.
- Duplicate/delayed Kubernetes observations cannot create two effect owners or regress job state.
- Rollout/drain tracks actual workers and preserves uncertain evidence.
- Kubernetes dependencies stay optional and have recorded dependency/security rationale.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update human deployment/architecture/job troubleshooting for the Kubernetes executor profile. State that Kubernetes workload status does not replace hfcache outcome evidence.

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
| Unit | Test provider reconciliation, object/spec validation, stable workload identity and stale observation refusal. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run provider/API integration against a controlled Kubernetes API fixture, then real disposable-cluster workload lifecycle tests. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Execute jobs through managed target workers, restart controller/worker pods gracefully and observe stable jobs through the existing UI/API. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
