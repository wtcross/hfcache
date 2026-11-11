# K8S-004: Package controller, Caddy and providers declaratively

| Field | Value |
| --- | --- |
| Status | pending |
| Plan | [Stage 5: Kubernetes deployment](../2026-11-10-plan-kubernetes-deployment.md) |
| Depends on | [K8S-003](k8s-003-storage-provider.md) |
| Owner | Unassigned until authorized activation |

## Outcome

Deliver reproducible manifests with safe defaults and no secrets or mutable deployment assumptions embedded.

## Required context

K8S-001 through K8S-003; existing `packaging/` container recipes, server/Caddy settings, current image build/release policy and documentation toolchain.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Add the agreed `packaging/kubernetes/` Kustomize base/owned-test/example overlays and validation fixtures; use pinned release artifacts rather than floating latest images.
2. Configure one controller StatefulSet replica, exclusive database PVC, single migration/startup ownership and explicit graceful update/drain behavior. The controller has no NFS mounts and Caddy has no DB mount.
3. Expose UI/API/MCP through Caddy on one origin/prefix with the existing loopback trust assumptions or an explicitly reviewed equivalent. Keep internal worker/provider transport separate and protected.
4. Define minimal distinct service accounts/RBAC, Secret mounts, network restrictions, read-only root filesystems and needed writable temp paths. Disable unnecessary service-account token mounts.
5. Add resource requests/limits and health/startup/readiness probes based on measured ownership/lifecycle requirements; target NFS health must not trigger controller restart storms.
6. Ensure render-time required values cannot silently select destructive reclaim policies, production targets or insecure TLS. Keep generated artifacts and private values out of Git.

## Acceptance criteria

- Manifests render deterministically and validate for the selected supported version matrix.
- Defaults cannot create multiple controller owners or place SQLite on unsafe storage.
- Public/internal routes and credential/volume isolation match the contract.
- The packaging does not auto-apply, publish images or enable production schedules.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Create a short human packaging README and deployment prerequisites/examples; update common server/web security references rather than duplicate them. Document generated versus operator-owned configuration clearly.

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
| Unit | Test rendered manifest policies, required-value refusal, replica/storage/privilege settings and secret exclusion. | not_run | Planning-only bundle; no implementation executed. |
| Integration | Validate rendered schemas/admission policies and deploy the owned-test overlay into a disposable cluster. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Run authenticated UI/API/MCP through the actual Caddy service/prefix and verify internal paths are not publicly writable. | not_run | Planning-only bundle; owned validation only, not production authorization. |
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
