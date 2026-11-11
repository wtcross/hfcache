# K8S-003: Implement constrained Kubernetes storage realization and fencing

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 5: Kubernetes deployment](../2026-11-10-plan-kubernetes-deployment.md) |
| Depends on | [K8S-002](k8s-002-executor-provider.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Bind approved NFS targets and exclusive DB storage while refusing unsafe node or resource reassignment.

## Required context

K8S-001/002; target specs/provider allowlists, STG safety rules, stage-4 ownership; Kubernetes PV/CSI/admission behavior and site storage prerequisites.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement fixed static NFS PV/PVC realization for exact existing archive roots with Retain policy and managed ownership; support explicit prebound approved claims without implicit root substitution.
2. Enforce approved server/export/mount options and workload/node bindings in the provider and admission policy. Prevent mutations to unrelated cluster resources; do not grant the public API cluster-admin credentials.
3. Validate DB volume storage class, Filesystem mode, supported ReadWriteOncePod/exclusive-attachment behavior and application single ownership; refuse unsafe NFS/hostPath/emptyDir defaults.
4. Verify actual NAS-visible writer identities and target mount/sentinel before admission. Preserve independent server-side read-only consumer enforcement.
5. Implement node-loss recovery as proven termination/fencing then reassignment, or a durable safe target pause. Never use NodeNotReady, pod deletion or lease timeout alone as proof.
6. Retain blocked mount/fence evidence and keep unrelated reads/targets usable. Test removal/retirement without deleting external archive content.

## Acceptance criteria

- An approved share configured in the UI can be realized and used through the constrained provider.
- Existing archive roots/UUIDs survive PV/PVC lifecycle with no dynamic-subdirectory surprise or reclaim deletion.
- Unapproved PV/pod authority and a second live DB/target owner are refused.
- Unknown node loss pauses conflicting work until actual fencing is established.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Write exact storage/node/export prerequisites and target realization/recovery procedures in the human Kubernetes guide. Keep critical split-brain warnings next to recovery steps.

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
| Unit | Test resource admission/allowlists, unsafe storage defaults, object ownership and fence-proof classification. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run real cluster PVC/executor binding and duplicate-owner tests with the selected disposable CSI/NFS configuration; label fake-driver tests separately. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Prove target registration, consumer read-only access and safe node-loss behavior in an authorized disposable environment; do not force-delete production owners. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
