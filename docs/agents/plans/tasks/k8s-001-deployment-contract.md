# K8S-001: Specify Kubernetes topology and safety prerequisites

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 5: Kubernetes deployment](../2026-11-10-plan-kubernetes-deployment.md) |
| Depends on | [CNC-008](cnc-008-concurrency-stage-acceptance.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Define a deployable single-controller topology without treating Kubernetes scheduling as archive fencing.

## Required context

CNC-008; current container/Caddy/server/security/deployment contracts; stage-5 design; sources S5–S8; current supported Kubernetes/CSI releases at implementation time.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Select the supported cluster/runtime/CSI version matrix and one packaging approach; record actual prerequisites and why the chosen storage supports SQLite ownership.
2. Specify controller/Caddy, target executor and constrained provider workloads, their volumes, credentials, services, probes and update/drain lifecycle.
3. Define exact target node/NFS source identity and fencing assumptions, including safe pause when node termination cannot be proven. Keep HA out of scope.
4. Specify approved-share static PV/PVC realization and admission-policy enforcement; explain why RBAC alone cannot validate PV server/export fields.
5. Define VM-to-cluster authority transfer, backup/restore and rollout compatibility boundaries before writing operational templates.

## Acceptance criteria

- All public/internal network, volume, credential and effect-owner boundaries have explicit owners.
- The DB cannot be configured onto an NFS/ephemeral/default unsafe volume by omission.
- Cross-node takeover requires actual fencing or refuses safely.
- Production/site prerequisites and disposable-test requirements are clearly separated.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Create the human Kubernetes deployment outline and update architecture/security ADRs. Keep common tasks linked to their canonical guides rather than cloning native documentation.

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
| Unit | Add configuration/schema policy cases for replica count, storage mode, unsafe volume types and unapproved provider effects. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Review/render prototype topology against current schema tooling without claiming it has run in a cluster. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Define exact install/drain/node-loss/restore acceptance journeys and the fixture prerequisites for each. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
