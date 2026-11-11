# Stage 5: Kubernetes deployment

| Field | Value |
| --- | --- |
| Status | draft |
| Created | 2026-11-10 |
| Authorization | Plan drafting only; implementation requires an instruction for this stage |
| Reviewed baseline | `2488e71025eba5e3e2c9015fa46676148e17dcf3`; revalidate the live checkout before activation |
| Selector | Existing [current plan](current.md), updated only during authorized activation |
| Program context | [Bundle router](support/stateful-control-plane/README.md) |

## Outcome

Package the completed control plane for Kubernetes without changing its job,
configuration or archive correctness semantics. Run one database-owning controller
on a non-NFS block-backed filesystem volume, with one effective executor owner per
storage target and the existing same-origin Caddy entrypoint for UI, API and MCP.

The supported initial availability model is restart recovery and safe paused recovery
on uncertain node loss, not a highly available SQLite control plane. Users retain
the same Library, Jobs and Storage targets workflows.

## Entry conditions and dependency

[CNC-008](tasks/cnc-008-concurrency-stage-acceptance.md) must be completed; canceled or missing evidence does not satisfy it.

CNC-008 must be completed. Choose a supported Kubernetes/CSI/runtime version matrix
at execution time and verify current upstream guidance, not frozen versions from a
planning document. Prepare an explicitly owned disposable cluster and storage fixtures;
static rendering alone cannot satisfy lifecycle/storage acceptance. Site-specific
production deployment and NAS permission changes require separate authorization.

## Scope and non-goals

In scope: Kubernetes execution/storage providers, declarative packaging, persistent
controller storage, target executor placement/fencing, Caddy/internal networking,
credentials/RBAC/security policy, lifecycle/backup/restore/host migration drills,
observability and human installation/operations documentation.

Out of scope: HA/multi-replica controllers, PostgreSQL, direct-worker SQL, independent
Kubernetes Job authority, automatic unsafe node failover, arbitrary NAS provisioning,
a second ingress/auth product, production rollout and image/registry publication.
Native/rootless deployments remain supported unless separately retired explicitly.

## Progressive context loading

Read this plan and the next eligible task; the task owns its context and evidence.
Use the [source map](support/stateful-control-plane/source-map.md) to locate current
contracts/modules, then load only relevant sections and ADRs. The shared
[authority design](support/stateful-control-plane/architecture-and-authority.md),
[migration/recovery](support/stateful-control-plane/migration-and-recovery.md),
[testing requirements](support/stateful-control-plane/testing-and-acceptance.md) and
[documentation policy](support/stateful-control-plane/documentation-maintenance.md)
are references, not a requirement to preload every stage. Stage 1 additionally owns
its [indexed-read compatibility matrix](support/stateful-control-plane/stage-1-read-contract.md).

Current repository contracts remain authoritative until deliberately amended in the
same work package as behavior. Allocate ADR/invariant identifiers from current indexes;
this plan does not reserve them. Source files and tests referenced by a task must be
located again if earlier stages have moved them.

## Technical design and implementation constraints

### Choose one declarative packaging path

Use a proposed `packaging/kubernetes/` Kustomize base with small example overlays and
schema/fixture checks. Do not implement Helm and Kustomize simultaneously. Set exact
supported versions and image digests in the implementation/release inventory, not
floating latest tags. Keep runtime settings/Secrets outside generated source.

Run the controller as one StatefulSet replica with explicit graceful update/drain
behavior. The DB PVC uses a supported CSI block-backed **Filesystem** volume; it is
not a raw device, NFS PVC, emptyDir or hostPath. Prefer supported ReadWriteOncePod,
verify its driver semantics and retain application single-owner checks. ReadWriteOnce
alone is not a one-pod guarantee. Run migrations as a single controlled startup step
under exclusive ownership, not concurrently in replicas/jobs. Caddy can share the
controller pod over loopback to preserve the current trusted-proxy boundary; only
Caddy is exposed publicly. The Caddy container does not mount the database.

### Keep the controller off artifact mounts

Only target executors/providers handle artifact storage. An executor can run multiple
independent repository tasks using stage-4 coordination while remaining the target's
single effect owner. Add Kubernetes-specific provider adapters behind existing typed
interfaces rather than move domain algorithms into templates.

Use one managed target executor workload per target. Database jobs remain the source
of desired/actual work; a Kubernetes pod/job object is not the job ledger. The initial
packaging need not create a Kubernetes Job for each sync. Any duplicate pod start or
retry must still pass the application attempt/target ownership checks.

### Realize approved shares without an unrestricted cluster administrator

Provide a distinct narrowly scoped storage/executor provider, not cluster-admin
credentials in the HTTP application. It translates validated approved share specs
into fixed static NFS PV/PVC and executor templates with Retain behavior. Existing
archives bind their exact root; a dynamic subdirectory provisioner must not silently
substitute a new empty directory. An operator can alternatively prebind approved
claims, but the intended UI registration path needs a working constrained realization
provider rather than remaining permanently pending.

RBAC alone cannot constrain arbitrary PV field values. Add application validation and
appropriate admission-policy restrictions for approved servers/exports, managed object
identity, allowed pod templates, credentials, node placement and ownership. The
provider may not mutate unrelated PVs/claims/workloads or set privileged/hostPath/
arbitrary-image parameters. Provisioning the NFS service/exports remains out of scope.

### Treat NFS writer access and fencing as site prerequisites

The old exact-host NFS policy does not automatically transfer to arbitrary cluster
pods. Establish which source identities the NAS actually sees, restrict allowed
executor nodes and prove server-enforced read-only consumer exports independently.
Do not broaden the NAS to a cluster-wide CIDR just to make scheduling succeed.

A target heartbeat, Kubernetes Lease, NodeNotReady or forced pod deletion does not
prove the previous NFS writer stopped. Permit cross-node executor reassignment only
after tested node/storage fencing or positive termination. Where such proof is absent,
the supported behavior is Target paused / needs operator fencing, not automatic
replacement. Do not advertise HA. Database-volume node recovery likewise needs the
CSI driver's actual exclusive-attachment guarantees; never force detach/reattach a
possibly live SQLite owner to make a rollout appear healthy.

### Preserve service and credential boundaries

Expose UI, REST and MCP through the same Caddy origin/prefix. Keep REST/MCP/Hub and
internal worker credentials separate in appropriate Secret mounts. Use a distinct
protected internal transport/listener for worker/provider messages, with authenticated
identity and network restrictions; it must not become a public writable route.
Preserve current HTTPS/Host/Origin/proxy rules and browser contract checks. Keep the
main controller service account unprivileged; disable unnecessary token mounts.

Health probes must not synchronously depend on NFS. Database readiness controls the
controller; target/provider health controls only target work. Avoid restart storms
from a slow share. Apply resource requests/limits and shutdown budgets based on owned
measurements, not guesses that kill live publication workers.

### Migrate and recover without dual writers

A reviewed operator procedure freezes old admissions/schedules, proves all real
executors drained, takes a final DB-aware backup, preserves controller/target identity,
changes writer access under explicit authority, restores execution paused, then
reconciles before admission. No payload movement is needed when mounting the same
approved shares. Do not run the old host and new target executors simultaneously.

Backups are requested through the database owner or another reviewed consistent
mechanism, not a CronJob opening the live DB PVC. Restore into an owned environment
with a fresh execution epoch and fenced old publishers. Protect secrets separately
and test skew between artifact snapshots and database backups. Keep downgrade and
cross-platform rollback subject to the same post-stage-2 authority barriers.

## Work packages

Task records own status, dependencies, execution notes and validation. This ordered
routing table deliberately does not duplicate task status. Default execution is one
package at a time; authorized independent coding uses isolated worktrees and explicit
file ownership, not concurrent writers to one checkout.

| Order | Task | Outcome |
| --- | --- | --- |
| 1 | [K8S-001](tasks/k8s-001-deployment-contract.md) | Specify Kubernetes topology and safety prerequisites |
| 2 | [K8S-002](tasks/k8s-002-executor-provider.md) | Implement Kubernetes executor lifecycle behind existing interfaces |
| 3 | [K8S-003](tasks/k8s-003-storage-provider.md) | Implement constrained Kubernetes storage realization and fencing |
| 4 | [K8S-004](tasks/k8s-004-declarative-packaging.md) | Package controller, Caddy and providers declaratively |
| 5 | [K8S-005](tasks/k8s-005-cluster-operations.md) | Implement lifecycle, backup and restore operations |
| 6 | [K8S-006](tasks/k8s-006-host-to-cluster-migration.md) | Rehearse host migration and cross-platform rollback barriers |
| 7 | [K8S-007](tasks/k8s-007-cluster-functional-security.md) | Validate cluster security, storage and user workflows |
| 8 | [K8S-008](tasks/k8s-008-kubernetes-stage-acceptance.md) | Close stage 5 and publish a human deployment handoff |

## Documentation deliverables

Create `docs/deployment-kubernetes.md` as the human install/operate entrypoint, plus a
short packaging README for parameters and examples. Update common operations,
backup/recovery/security/server/consumer and web deployment guides rather than copy
them into a second manual. Route readers by deployment profile early. Keep native and
rootless guides while supported; retire only truly duplicated or obsolete content
after replacement and link checks. Explicitly document single-controller availability,
NFS writer prerequisites and safe paused node-loss recovery near the relevant actions.

Every implementation package must update the affected human documents, examples,
contracts and tests together, or record a justified no-impact conclusion. Creating,
consolidating or removing a human document requires an owner and link/example review.
Execution records stay in `docs/agents/`; supported product instructions do not depend
on these plans. Preserve retained agent history, technical IDs and provenance.

## Acceptance and validation

- Declarative packaging renders reproducibly, uses reviewed pinned artifacts and
  enforces one controller/DB owner on a supported non-NFS filesystem volume.
- The controller has no artifact mounts; workers never mount/open the DB. Storage
  realization is constrained and supports the documented UI target workflow.
- Public UI/API/MCP retain one Caddy endpoint and their security boundaries; internal
  execution/provider access is authenticated and not publicly exposed.
- Owned-cluster tests prove graceful drain/restart, migration ownership, duplicate
  start handling, database restore and exact target binding. Actual storage/NAS/CSI
  checks are clearly distinguished from mocked fixtures.
- Node loss either performs proven fencing before reassignment or enters a safe pause;
  forced pod deletion/heartbeat expiry alone never starts a conflicting publisher.
- The VM-to-cluster and rollback runbooks prohibit dual writers and are rehearsed in
  owned environments. Database and artifact snapshot skew is reconciled safely.
- Source and required disposable-cluster gates pass; human guides cover installation,
  normal operations, backup/restore and exceptional recovery with progressive disclosure.
  Production readiness still requires the stated site-specific acceptance/authorization.

Use the concrete test layers and evidence requirements in the shared testing reference.
Run focused unit/integration/functional checks at each work package and the applicable
repository gate. [K8S-008](tasks/k8s-008-kubernetes-stage-acceptance.md) owns integrated
stage acceptance, including `scripts/check.sh --require-web --with-build` and required
owned-environment checks that are not part of that script. A required failure or
missing prerequisite blocks completion; a source gate does not prove a deployed host.
No passing check or production benchmark is claimed by this planning bundle.

## Migration and rollback

Gracefully stop new admissions, prove target executors and the database owner stopped,
and retain PVCs/PVs/Secrets/backups. Rolling an image back must respect schema and
read/worker protocol compatibility. Returning to the old host requires explicit
ownership transfer, current database state and storage fencing; old TOML or stale
receipts are not a rollback source. Do not force-delete a possibly live owner or
change reclaim policies to make resources disappear. Preserve evidence on failed
rollouts and keep healthy metadata reads available where safely possible.

## Execution and handoff

On an explicit implementation instruction, reconcile the existing selector and mark
this plan active without deleting other work. Start only a task whose required
dependencies are complete. Preserve failed-check evidence and record specific blockers
and next steps before interruption. Do not advance a canceled dependency by assumption.
Maintain appropriate existing progress/handoff records and current delivery policy;
no new mandatory commit-prefix or publication permission is introduced.

Complete this stage only after its acceptance is evidenced and its human documentation
matches implemented behavior. Mark the plan completed, clear active selection and
retain all records. Later stages remain drafts until separately authorized. Record
installed rollout, NAS/storage changes, image publication and schedule enablement as
separate operator actions, never as implicit implementation steps.

## Lifecycle

- 2026-11-10: Drafted at the user's request; no implementation or deployment started.
