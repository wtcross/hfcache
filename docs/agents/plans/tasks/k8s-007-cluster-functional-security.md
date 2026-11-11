# K8S-007: Validate cluster security, storage and user workflows

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 5: Kubernetes deployment](../2026-11-10-plan-kubernetes-deployment.md) |
| Depends on | [K8S-006](k8s-006-host-to-cluster-migration.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Produce real owned-cluster evidence for the supported deployment rather than treating valid YAML as a deployment proof.

## Required context

All preceding K8S tasks; selected runtime/CSI/NFS matrix; current browser functional/security tooling and testing-and-acceptance.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Run complete Library/configuration/Jobs/Storage targets workflows through real Caddy/UI/API/MCP with matching built artifacts and distinct credentials.
2. Test blocked internal routes, least-privilege service accounts, unapproved PV/pod specs, secret redaction and inability of ordinary API users to change deployment authority.
3. Exercise pod restart, duplicate start, node loss, volume exclusivity and fenced-or-paused target recovery. Record actual NAS/CSI proof separately from API mocks.
4. Run concurrent sync/verification/maintenance, SQL read responsiveness and target outage isolation under the selected resource budgets.
5. Run migration, database backup/skewed restore and rollback-refusal acceptance; preserve failure artifacts and resource cleanup evidence in the owned cluster.
6. Record supported/unsupported matrix entries honestly. Missing required storage or browser prerequisites block the corresponding acceptance rather than count as skipped success.

## Acceptance criteria

- The supported packaging works through the actual security/proxy/storage boundaries in the documented fixture matrix.
- A second owner or unproven node takeover is refused or safely paused.
- User workflows remain simple and consistent with previous stages.
- No production readiness is inferred from static rendering or an unrepresentative storage mock.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update installation/troubleshooting/support-matrix guidance from observed behavior, keeping raw evidence and execution notes under agent/test artifacts.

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
| Unit | Run final rendered-policy/authorization/protocol-negative suites. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Run the complete real cluster lifecycle, storage, provider and restore integration matrix. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Run built-browser/CLI/MCP acceptance plus actual authorized NFS/CSI node-failure and concurrent-work drills. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
