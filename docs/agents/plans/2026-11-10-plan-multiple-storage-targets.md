# Stage 3: Multiple storage targets

| Field | Value |
| --- | --- |
| Status | completed |
| Created | 2026-11-10 |
| Authorization | Explicit stage-3 implementation instruction, 2026-11-14; bounded use of supplied development NFS exports only |
| Reviewed baseline | `2488e71025eba5e3e2c9015fa46676148e17dcf3`; revalidate the live checkout before activation |
| Selector | Existing [current plan](current.md), updated only during authorized activation |
| Program context | [Bundle router](support/stateful-control-plane/README.md) |

## Outcome

Make storage destinations first-class application resources. An administrator can
register an approved existing NFS share in the UI, validate its binding, and choose
that destination when adding or editing a model/dataset. The library presents one
repository identity with its actual placements, not duplicated unrelated libraries.

Adopt the existing archive as the initial target without moving bytes or changing
its sentinel UUID. Each target retains an independent valid archive layout. Keep
global mutation serialization until stage 4 proves narrower coordination.

## Entry conditions and dependency

[DBJ-010](tasks/dbj-010-state-stage-acceptance.md) must be completed; canceled or missing evidence does not satisfy it.

DBJ-010 must be completed. Reconcile the live state schema, typed worker interface,
configuration authority and backup policy before extending target management.
Prepare at least two owned target fixtures. Actual NFS/helper checks require an
explicit disposable environment; production mounts and exports are not fixtures.

## Scope and non-goals

In scope: target lifecycle/identity, approved-share registration, bounded storage
provider operations, target-specific placements/policies, library destination UI,
locator/metadata qualification, migration of the default target, outage isolation,
tests and documentation.

Out of scope: NAS server/dataset/export creation, arbitrary mount commands or paths,
cross-share hardlinks/deduplication, automatic byte movement/deletion, replication
policy, per-repository ACLs, more concurrent jobs and Kubernetes provisioning.
Schema support for multiple placements must not force a complex multi-copy UI.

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

### Separate registration, realization and observed health

A target has a stable ID, friendly name, expected archive UUID, validated NFS
server/export binding, provider version, desired enabled state, capacity policy and
last observations. Saving desired configuration is a quick DB transaction. A typed
provider operation performs mount/validation asynchronously and records its result.
The UI can show Checking or Unavailable without blocking unrelated reads or edits.

Binding a target is not authorization to create or alter a NAS export. Existing
nonempty archives require exact adoption checks; newly empty roots require a
separate explicit initialization action through the archive engine. Never initialize
an existing root because its sentinel is missing, or write into a local directory
when NFS is absent. Validate expected mount type/export/sentinel and needed semantics
at realization and again before a mutating job.

### Keep privilege in a narrow provider

The current-host implementation uses a constrained helper/provider for approved NFS
sources and deterministic managed mount locations. Requests carry typed target IDs
and validated specs, not shell snippets. Preserve native/rootless confinement,
read-only guards and actual host mount checks. Bound blocking work outside HTTP
workers; hard-mounted NFS cannot be made safe by claiming a request timeout killed I/O.

Use a deployment allowlist for reachable NFS servers/exports and allowed mount
options. Record errors without leaking credentials. The provider interface must
support a future Kubernetes implementation without teaching the core API Kubernetes
objects. Do not add a privileged HTTP application process to avoid a helper.

### One coherent archive layout per target

Private cache, staging and publication placement must retain the selected target's
hardlink/rename guarantees. Explicit copy mode retains its extra capacity needs.
Detect duplicate roots/sentinel UUIDs and overlapping/alias registrations before
granting another owner. Do not assume two exports necessarily represent independent
capacity; retain a capacity-domain identity seam for stage 4.

A job snapshots its target/spec version at admission. Changing the default destination
or a target display name cannot retarget accepted work. Existing consumers continue
to copy exact immutable publications from their target's read-only export.

### Desired placement is not physical movement

The default UI exposes one Storage destination selector per library entry. Preserve
separate actual placement records so changing desired destination leaves old copies
visible and retained. A subsequent Sync populates the requested target; there is no
implicit deletion of the old one. A future explicit move/retire operation is outside
this stage unless already supported by the reviewed contracts.

Retiring a target prevents new scheduling and retains historical identities and
publication locators. Drain/disable must account for accepted jobs. Do not erase
referenced target rows or unmount storage under an active executor. A default target
must be unambiguous, but legacy v1 clients stay pinned to their original adopted target
rather than follow a new default silently. Multi-target requests need the versioned
contract or a classified unsupported/ambiguous error.

### Keep trust and outage scope honest

REST/MCP/browser access remains whole-library metadata access. Target selection is
not a new ACL feature. Each NFS consumer must be entitled to the contents of its
published export, enforced read-only by the server. Preserve restricted-repository
credential policy and do not imply different targets automatically provide tenant
isolation. One unavailable target should mark its placements stale/unavailable;
other targets and database operations must remain usable.

## Work packages

Task records own status, dependencies, execution notes and validation. This ordered
routing table deliberately does not duplicate task status. Default execution is one
package at a time; authorized independent coding uses isolated worktrees and explicit
file ownership, not concurrent writers to one checkout.

| Order | Task | Outcome |
| --- | --- | --- |
| 1 | [STG-001](tasks/stg-001-target-contracts.md) | Define target identity, lifecycle and compatibility |
| 2 | [STG-002](tasks/stg-002-target-state-and-placements.md) | Implement target state and placement resources |
| 3 | [STG-003](tasks/stg-003-host-storage-provider.md) | Implement constrained current-host storage realization |
| 4 | [STG-004](tasks/stg-004-target-aware-execution.md) | Route jobs through exact target contexts |
| 5 | [STG-005](tasks/stg-005-target-qualified-reads.md) | Expose storage-qualified metadata and consumer locators |
| 6 | [STG-006](tasks/stg-006-storage-ui.md) | Add Storage targets and destination selection to the UI |
| 7 | [STG-007](tasks/stg-007-target-safety-drills.md) | Validate multi-target isolation and migration safety |
| 8 | [STG-008](tasks/stg-008-target-stage-acceptance.md) | Close stage 3 and consolidate single-root guidance |

## Documentation deliverables

Create or adopt a canonical human Storage targets guide for register/test/select/
disable workflows. Update storage requirements, configuration, consumers, API/MCP,
recovery and web library/admin guides. Explain existing-share registration versus
NAS provisioning and desired destination versus actual stored copies. Consolidate
single-root assumptions in examples, retaining explicitly supported legacy-default
behavior. Keep mount/security details in linked operator references rather than the
normal Add model form. Preserve historical agent/environment documentation.

Every implementation package must update the affected human documents, examples,
contracts and tests together, or record a justified no-impact conclusion. Creating,
consolidating or removing a human document requires an owner and link/example review.
Execution records stay in `docs/agents/`; supported product instructions do not depend
on these plans. Preserve retained agent history, technical IDs and provenance.

## Acceptance and validation

- The original archive is adopted without rewriting payloads, manifests, sentinel or
  historical publication IDs; new targets have stable independent identity.
- UI/API users can save approved share definitions, observe validation, and select
  destinations for library entries without editing monolithic TOML.
- Jobs, metadata, verification and consumer locators are explicitly target-qualified;
  no path guessing, default retargeting or target-name collision changes authority.
- Missing mounts, wrong sentinels, alias roots and unsupported link/rename semantics
  refuse writes without local-directory fallback or silent copy mode.
- Changing destination/disabled/retired state does not delete existing publications
  or unmount beneath active work. One target outage does not stall ordinary reads.
- Two-target source/functional tests and required authorized NFS/provider tests have
  truthful evidence; strict gate and current human documentation pass acceptance.

Use the concrete test layers and evidence requirements in the shared testing reference.
Run focused unit/integration/functional checks at each work package and the applicable
repository gate. [STG-008](tasks/stg-008-target-stage-acceptance.md) owns integrated
stage acceptance, including `scripts/check.sh --require-web --with-build` and required
owned-environment checks that are not part of that script. A required failure or
missing prerequisite blocks completion; a source gate does not prove a deployed host.
No passing check or production benchmark is claimed by this planning bundle.

## Migration and rollback

The migration retains the original target identity. Before any new-target publications,
a controlled UI/profile rollback may select the original destination while preserving
new target records. After multiple targets contain state, older single-root binaries
cannot safely own the system without explicit export/reconciliation and compatibility
assessment. Disabling a target is not a rollback that deletes its data. Provider
failure must preserve its desired spec, observed status and existing mount evidence.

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

- 2026-11-14: Activated on clean `ca22614` after completed DBJ-010. STG-001 owns baseline reconciliation and compatibility inventory. Stages 4–5 remain draft.

- 2026-11-14: STG-001 completed with explicit singleton inventory, contracts/pure validators and green source/owned gate. Task records retain exact evidence; STG-002 is next eligible. This is not stage acceptance or actual NFS validation.

- 2026-11-28: Completed Stage 3 in [STG-008](tasks/stg-008-target-stage-acceptance.md) in this local commit. The task records the installed two-target workflow, strict source/build result and operator rollout boundaries. The selector is clear. Stages 4 and 5 remain draft.
