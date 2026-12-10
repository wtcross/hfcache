# Stage 4: Controlled concurrency

| Field | Value |
| --- | --- |
| Status | active |
| Execution model | `gpt-6.2-astra` with `ultra` reasoning for architecture, review and critical work, including coordination, fencing, safety and acceptance. `gpt-6.2-sol` may handle routine implementation and checks on reviewed designs. |
| Created | 2026-11-10 |
| Authorization | CNC-001 through CNC-008, source and authorized disposable fixtures, 2026-11-28 |
| Reviewed baseline | `2488e71025eba5e3e2c9015fa46676148e17dcf3`; Stage 3 completed at `3fd6b34` before activation |
| Selector | Existing [current plan](current.md), updated only during authorized activation |
| Program context | [Bundle router](support/stateful-control-plane/README.md) |

## Outcome

Allow unrelated model/dataset syncs to transfer and verify concurrently while keeping
one database owner and one effective archive executor owner per target. Replace the
single long-held archive lock only after every shared resource has an explicit safe
coordination rule. The initial granularity is target plus repository, not just SHA.

Concurrency is a throughput feature, not a reason to expose scheduling machinery to
users. The UI continues to show ordinary jobs with clear queue reasons and measured
progress; the controller enforces conflict, capacity and ownership rules.

## Entry conditions and dependency

[STG-008](tasks/stg-008-target-stage-acceptance.md) must be completed; canceled or missing evidence does not satisfy it.

STG-008 must be completed, including target identity/provider and required isolation
evidence. Audit the actual post-stage-3 mutation graph, not the original review's
assumptions. Obtain a complete crash/overlap fixture before enabling any narrower
lock mode. Runtime concurrency starts disabled until the scoped implementation passes.

## Scope and non-goals

In scope: resource conflict inventory, isolated execution contexts, scoped ownership,
bounded worker pools, fair durable scheduling, shared capacity reservations,
publication/retention coordination, safe cancellation/drain, concurrency UI feedback,
stress/fault testing and documentation.

Out of scope: multiple controllers or direct SQL writers, unfenced distributed
publishers, concurrent mutating workflows for different revisions of the same
repository/target, cross-share deduplication, PostgreSQL, Kubernetes rollout and new
archive retention semantics. A global-serialization mode remains available as a
controlled operational fallback, not a return to file-based control state.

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

### Establish a conflict matrix, not one magic lock key

Different SHAs of one repository share cache, current references, retention and
possibly publication-generation state. Start with one active mutating workflow per
(target, repository) and deduplicate resolved SHA work within that scope. Different
repositories may transfer/hash concurrently. Allocate immutable publication identities
and generations without reuse and preserve the intended current-reference order.

| Resource | Initial rule |
| --- | --- |
| Controller database | Single serialized writer, short transactions |
| Target executor ownership | One effective owner; cross-process local ownership on one host |
| Repository/target mutation | Exclusive for sync/repair/prune/purge and affected cache mutation |
| Target publication/reference commit | Short target-scoped publication authority; no transfer while held |
| Verification/consumer-related retention | Exact-publication pins and documented grace rules; no deletion beneath an active operation |
| Cache garbage collection | Exclude all relevant active producers/readers; target-wide maintenance if scope cannot be proven smaller |
| Shared free capacity | Reservations per declared capacity domain, plus live safety rechecks |

The implementation must audit whether any legacy catalog/counter/journal update has
a wider scope. Keep the broader exclusion until that shared state is removed or given
its own owner. Do not merely change the flock key and assume the algorithms became
thread-safe.

### Keep database claims separate from effect ownership

Use SQL to represent queued items, reservations and expected ownership, not a
transaction held for an entire job. Local executor ownership, producer lifetime and
publication coordination protect actual effects. Define a lock/resource acquisition
order and never wait on NFS while holding the DB transaction. Bind callbacks and
finalization to the active attempt/epoch.

On the initial single host, retain actual process-lifetime locks and join/terminate
owned producers before releasing conflict scope. A failed heartbeat is not evidence
that a worker stopped; an old producer may still be writing cache files. Do not
release reservations or reassign conflicting publication rights until effects are
safe. Kubernetes node reassignment remains a separate stage-5 fencing problem.

### Reserve real shared capacity conservatively

Several admitted jobs must not each assume the same free bytes are available. Track
remaining reservations in the actual capacity domain, accounting for downloads,
copy-mode publication, temporary staging, retention and conservative uncertainty.
Two targets on one quota/filesystem cannot automatically receive separate budgets.
Use validated provider identity or an explicit operator binding; when independence
cannot be established, schedule conservatively rather than guess.

Capacity estimates remain estimates. Recheck free space before allocation/publication,
handle external storage use and underestimated sizes, and pause/refuse cleanly without
publishing partial snapshots. Do not claim logical variant bytes are physical unique
allocation. Reservation release/resize must be idempotent and recover after crashes.

### Bound throughput and maintain fairness

Configure total active workflows plus file-transfer/hash budgets; do not multiply
per-job worker counts into an unbounded total. Queue work durably and fairly across
targets/repositories, retaining batch-job partial results. Return meaningful waiting
reasons such as another operation on this repository, target unavailable, or space
needed. Retry/priority/cancellation cannot bypass conflict ownership.

### Preserve publication and maintenance safety

Keep complete immutable staging and exact manifest validation. Publish through the
single target commit authority, then finalize SQL with the existing recovery bridge.
Prevent an older/stale attempt from replacing newer intended current state. Prune,
purge, repair and garbage collection have explicit conflicts with active producers,
publication pins and grace periods. Retain existing no-delete-on-disable policy and
preservation of unexplained evidence. Only expose concurrent mode after crash and
mixed-maintenance tests pass, with the legacy global owner demonstrably drained.

## Work packages

Task records own status, dependencies, execution notes and validation. This ordered
routing table deliberately does not duplicate task status. Default execution is one
package at a time; authorized independent coding uses isolated worktrees and explicit
file ownership, not concurrent writers to one checkout.

The November 30 resumption assigns one agent to CNC-004 through CNC-008.
Where model selection is available, use Sol at medium for implementation and
low for routine checks. Reserve Astra at medium for focused review of ownership,
publication or recovery. High effort requires a specific unresolved correctness
issue. The first three rows preserve the assignments for completed work.

| Order | Task | Outcome | Model | Reasoning effort |
| --- | --- | --- | --- | --- |
| 1 | [CNC-001](tasks/cnc-001-resource-conflict-contract.md) | Audit shared resources and specify the conflict contract | `gpt-6.2-astra` | `ultra` |
| 2 | [CNC-002](tasks/cnc-002-isolated-execution-contexts.md) | Remove shared mutable execution state | `gpt-6.2-sol` | `high` |
| 3 | [CNC-003](tasks/cnc-003-scoped-ownership.md) | Implement scoped conflict ownership and safe claim recovery | `gpt-6.2-astra` | `ultra` |
| 4 | [CNC-004](tasks/cnc-004-capacity-and-fair-scheduler.md) | Add bounded concurrency and shared capacity reservations | `gpt-6.2-sol` | `medium` |
| 5 | [CNC-005](tasks/cnc-005-publication-and-maintenance.md) | Serialize publication and coordinate maintenance safely | `gpt-6.2-sol` | `medium` |
| 6 | [CNC-006](tasks/cnc-006-concurrency-adversarial.md) | Stress conflict, capacity and stale-worker failure paths | `gpt-6.2-sol` | `medium` |
| 7 | [CNC-007](tasks/cnc-007-concurrency-ux.md) | Expose simple concurrency controls and queue explanations | `gpt-6.2-sol` | `medium` |
| 8 | [CNC-008](tasks/cnc-008-concurrency-stage-acceptance.md) | Close stage 4 and validate serialized fallback | `gpt-6.2-sol` | `medium` |

## Documentation deliverables

Update jobs/configuration/operations/storage/recovery and architecture/invariants
alongside each change. Explain concurrency limits, waiting reasons and capacity
behavior in normal operator terms; put ownership ordering and lease details in linked
technical references. Consolidate superseded global-lock instructions only after the
new mode and transition are proved, retaining single-owner and producer-lifetime
rationale. Do not present the new design as arbitrary multi-host writer support.

Every implementation package must update the affected human documents, examples,
contracts and tests together, or record a justified no-impact conclusion. Creating,
consolidating or removing a human document requires an owner and link/example review.
Execution records stay in `docs/agents/`; supported product instructions do not depend
on these plans. Preserve retained agent history, technical IDs and provenance.

## Acceptance and validation

December 7 amendment for CNC-005. The installed managed-provider mount exposed a
prerequisite to publication qualification. Qualify authenticated abort and physical
retirement of the original mounted operation where validation never launched.
Preserve holds across uncertain launch, changed ownership and failed withdrawal.
The new artifact and the already running disposable broker have different recovery
procedures. The latter needs case-specific administrative authority and evidence
before either designated mount can be reused. Source fixture repair, provisioned
strict validation and harness retention proceed independently. CNC-005 owns both
acceptance results. CNC-006 and CNC-008 remain subject to their existing dependencies.

December 9 amendment for CNC-005. Qualify the native peer and activation
witness's positive observation of the original exclusive flock while unrelated
kernel locks change. Preserve ownership on inconclusive observations. Bind the
strict source gate and the installed workload to the resulting candidate.
Retire any failed disposable selection under its original authorities before
reserving the designated exports again.

The December 7 installed follow-up found that the temporary service-UID search
permission used by provider validation also allowed that UID into the mounted
exports from the host. Before any job admission, qualify a fresh disposable
layout with one protected local parent for both targets. Withdraw its temporary
search grant after the original validators retire. Prove host denial with the
actual credentials and prove access through the separately confined role views.
Compare both validated host mount IDs and NFS filesystem IDs with the live kernel
records before closing the grant. Commission the two numbered seats with the
same count as their supervisors.
Check retained search handles using each task's credentials, file descriptors,
root and working directory before and after removing the temporary grant.
Keep the original issuer unit observable through normal broker shutdown.

The [December 8 installed witness refusal](tasks/cnc-005-publication-and-maintenance.md#december-8-installed-witness-refusal)
adds one CNC-005 prerequisite. Establish the original host mount namespace
before witness confinement, retain a read-only kernel view of it, and compare
its current contents with a fresh PID 1 mount table for every challenge.
Qualify live changes in the original namespace and refusal after a namespace
change. Recommission the matching artifacts on the designated children after
ordinary withdrawal and independently established absence.

The installed fixture Hub must bind the endpoint in the commissioned writer
bootstrap. Before admitting a new Sync, qualify a TLS metadata read for
that case and repository on the same endpoint. Preserve the original
controller, reservations and physical withdrawal order on a failed run.

The December 8 source run exposed a failure during a 10,000-entry Library
import. Diagnose the original invocation and qualify that import at its
existing limits, including its audit, destination and privacy requirements.
Separately, the installed cache contender must establish the physical cache
member's identity and contents before and after the measured refusal.

The December 8 [commissioned planning run](tasks/cnc-005-publication-and-maintenance.md#december-8-commissioned-planning-run)
reached the original ticket refresh and decline paths on both seats. Establish
where each exchange stops before commissioning further jobs. Preserve the
original protocol deadlines, peer authentication and retirement requirements.
The separate source work covers valid fixture credential generation, controlled
observation freshness and inherited-listener startup evidence. Qualify the
resulting tree on the provisioned guest.

The [December 8 claim observation](tasks/cnc-005-publication-and-maintenance.md#december-8-installed-claim-observation)
reached a later boundary on one original writer. Qualify reuse of immutable
mount-table parsing against fresh kernel bytes in the same parser mode.
Measure the repeated work in the observed views and preserve every identity
and deadline check. Diagnose the separate claim refusal before treating a
faster planning exchange as a successful transfer. Schedule the next strict
guest gate outside the installed commissioning workload on this host.

Case `fe50d7b22cdf` located the authenticated claim refusal in the capacity
proposal writer. CNC-005 must carry the originally enrolled publication
digest through the attempt seal, protected backup and stopped inspection.
Qualify an additive migration from the accepted schema 21 with both proposal
forms, preserved capacity history and a refusal by the predecessor reader.
Recommission only after ordinary closure of the original installed case
and independent absence of both designated children.

The first schema 22 case obtained two allocations. Its first two complete
payloads were separated by 19.58 seconds. Retain that negative result.
Use distinct fixture repositories and record the origin's configured chunk
size for the next transfer measurement. Compare the actual write intervals
and commit locks. Scope the descriptor-open test probe to the reader call,
exercise pytest's default and failed-only cleanup, and run the strict gate
on the resulting source.

A second group of descriptor fault tests reproduced the same cleanup failure
under failed-only pytest retention. Give the shared patch fixture an explicit
dependency on the test directory so fault injection ends before directory
cleanup. Exercise both retention policies, including module-local directory
fixtures, then qualify the exact tree in the provisioned source guest.

The December 8 full run reached the combined browser coverage suite after
19,772 Python passes. The suite exhausted its 240-second budget. A separate
four-worker run identified the configuration replacement retention case at
its ten-second limit. Profile the comparison and replacement cases through
their real read and draft paths. Address measured work or provision sufficient
CPU capacity. Preserve their payload sizes, held reservations, validation,
refusal and original-draft assertions, both deadlines and the coverage
thresholds. Exercise the full component command before the next strict gate.
The installed case continues under its original controller during this work.

The corrected string paths passed both retained-draft cases in the combined
run. Its indexed repository component captured the real loading screen at its
first publication assertion. Synchronize that fixture with the read started
by the mounted component. Exercise a delayed original response and retain the
accessible publication, pagination, provenance and digest assertions.
The browser manifest records its source commit. Qualify the proposed working
branch commit itself and advance that same object after the successful gate.

The clean wheel installation also needs dependency metadata for offline
resolution. Provision the source guest with the locked base versions and
verify a fresh installation from the wheel's own dependency declarations
with networking disabled. Keep the resolver's output in failed smoke logs.

Both writers subsequently reported lost control. Qualify the cumulative
content-read denominator across spool and cache hashing. Keep the two
original allocations until the original API records their actual disposition.
The manual observer encountered a stale test-2 expectation in its external
fixture precheck. A corrected read-only precheck for this held installation
needs its own operator authority. Fresh commissioning binds the observer
to the creator and both successful validation receipts.

The [December 8 administrative retirement](tasks/cnc-005-publication-and-maintenance.md#december-8-retirement-of-the-two-unpublished-syncs)
withdrew both designated mounts after the two original observers recorded their
stopped workers. The old SQL grants, staged data and four enrolled journals
remain in custody. Compare the successor's read-only journal plan and physical
preimages before admission. A case-specific disposition that accounts for
both stopped, unpublished adoptions is a prerequisite for the test-3 workload.

The strict browser retry check must start observation of the admitted retry
before launching its clean worker. Join that original worker and confirm the
terminal database outcome before measuring browser delivery. Keep the current
assertion and workflow deadlines and exercise both external URL prefixes.

- Two unrelated repositories demonstrably overlap in transfer/verification, while
  conflicting target/repository mutation and alias-to-same-SHA requests do not.
- The complete shared-resource audit has an explicit owner/exclusion for cache,
  references, counters, journals, verification, retention and maintenance.
- Total worker/resource limits and shared-capacity reservations remain correct under
  concurrent admission, estimate error, restart and external disk pressure.
- A stale or lost worker cannot update SQL outcomes or retain conflicting publication
  authority after replacement. No timeout is accepted as NFS fencing evidence.
- Publication/retention/repair/verification and consumer guarantees remain correct
  through fault injection and actual authorized NFS concurrency tests.
- Stage-1 read latency remains within the agreed budget during concurrent progress;
  jobs display honest queue reasons without new operator ceremony.
- Strict source/functional gates and current human operating/recovery documentation
  pass; production concurrency enablement remains separately authorized.

Use the concrete test layers and evidence requirements in the shared testing reference.
Run focused unit/integration/functional checks at each work package and the applicable
repository gate. [CNC-008](tasks/cnc-008-concurrency-stage-acceptance.md) owns integrated
stage acceptance, including `scripts/check.sh --require-web --with-build` and required
owned-environment checks that are not part of that script. A required failure or
missing prerequisite blocks completion; a source gate does not prove a deployed host.
No passing check or production benchmark is claimed by this planning bundle.

## Migration and rollback

Pause new concurrency admissions and drain actual workers before selecting the
supported globally serialized scheduler mode. Preserve jobs, reservations, publication
state and database schema; do not restore old operation stores or delete lock files.
If a producer cannot be proved stopped, retain the affected hold and preserve evidence.
Never start a legacy global-lock binary beside scoped-lock executors. Production lock
handover and enablement require an explicit operator change window.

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
- 2026-11-28: Activated after verification of the STG-008 adoption and exact-tree strict gate. CNC-001 audits the serialized runtime.
