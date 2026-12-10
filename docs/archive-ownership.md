# Archive execution ownership

One writer host owns the original local flock across all targets.
The default database execution profile serializes archive commands and
shares one active workflow slot between the writer and credential-free
verifier. A single Sync can prefetch the next repository while hashing
the previous one. It owns both activities until its producer joins.
A protected native handover can select bounded preparation for unrelated
repositories in a separately commissioned cohort. Publication, catalog
updates, whole-target maintenance and unknown effects retain their wider
exclusion. [AD-17](adr/ad-17.md)
and [the job execution contract](jobs.md#claimed-execution-and-worker-roles)
describe the supported mode.

Each entry below specifies the minimum exclusion for an archive effect.
An executor retains global exclusion wherever the resource, its owner or the
lifetime of its effects cannot be proved.
The formal phase claims and acquisition order are in
[decision 184](adr/decision-184.md).

## What a command touches

In the globally serialized profile, a guarded archive command takes the
original local lock and proves the mount, sentinel and storage capabilities.
Its probes create, write, fsync, link, rename and remove owned entries
under `.store/health/probe-*`.
Copy policy skips the hardlink capability probe. Native target work also
pins and revalidates the admitted private mount, physical identity, archive
UUID and original lock inode. These probes can write even when the whole command has nothing to publish
or remove. A scoped planning ticket inspects the target passively. Its issuer
requires an earlier successful exclusive validation for the same target,
policy and boot before granting physical work.
[Command services](../src/hfcache/services/commands.py),
[preflight](../src/hfcache/preflight.py) and
[target guard](../src/hfcache/job_target_execution.py).

| Operation | Storage effects and required owner |
| --- | --- |
| Sync, new SHA | The run owns a journal under `.store/transactions/` and its report under `runs/`. Each publication owns a separate transaction journal, Hub snapshot download and local completeness check, staging tree and pending manifest, immutable tree and manifest, per-SHA and current refs. Hash reuse reads other retained instances of the same repository. The repository owner covers planning through consumption of its snapshot. The target commit owner serializes promotion, refs and catalog publication. Sync may also perform recovery, retention and supplemental writes described below. [Sync](../src/hfcache/sync.py), [publication](../src/hfcache/publication.py). |
| Sync, retained or disabled | Reobserving a retained SHA can replace current without transferring any bytes. A disabled entry causes no publication or deletion. Even an unchanged run can capture tags and rebuild the **whole** repositories catalog with the complete Library/configuration overlay before persisting its report and closing its journal. The run cannot infer an empty write set from the transfer count. [Sync](../src/hfcache/sync.py), [catalog capture](../src/hfcache/catalog_capture.py). |
| Verify a revision, a run's new publications, or the full archive | Resolve scope, pin the exact retained publication and manifest digest, hash its tree, write the run report, then merge `published/catalog/verification.json`. The merge rereads prior findings and retained refs across the target. Full mode also supplies the last-full headline. Freeze scope before hashing, sample the catalog version before merge, and hold the target commit range only for the version recheck and report/catalog write. A stale sample resamples and writes neither artifact. A fresh narrow result must preserve unrelated findings and the full-run rate. For a run-scoped verification the run describes the SHAs, while resolution observes the currently retained publication for each. Missing or damaged evidence can produce a finding with no pinnable tree. Preserve the wider hold for unresolved scope. The initial candidate takes exclusive repository ownership even for an exact verifier. Full and unresolved multi-repository scope require target-wide exclusion. [Verification](../src/hfcache/verification.py). |
| Catalog refresh and joined Sync/repair capture | Replace repository tag snapshots and publication-bound observation/card JSON under `published/metadata/{tags,observations,cards}`. Create approved namespace parents and unique temporary siblings. Extraction reads exact refs, manifests and bounded publication content. The writer validates the whole journal namespace, with narrow exceptions for the caller's active Sync or a proved committed repair in grace. Preserve target-wide exclusion for this validation until its proof accounts for other live owners. The repository owns tag replacement and exact-publication pins cover extraction and install. [Capture](../src/hfcache/catalog_capture.py), [refresh](../src/hfcache/catalog_refresh.py) and [writer](../src/hfcache/catalog_storage.py). |
| Prune, including automatic retention | Select and revalidate the oldest eligible noncurrent revision. Persist the plan, scan/delete from the canonical Hub cache, remove the per-SHA ref, move the exact tree/manifest into transaction trash, rebuild the catalog, commit logically, preserve original manifest and reason under `audit/pruned/`, remove owned trash and empty containers. The repo owner protects selection and current. Target maintenance excludes cache users and active pins before the first destructive effect. [Retention](../src/hfcache/retention.py). |
| Purge | Recheck unmanaged status, every retained revision and unknown/grace entries under ownership. The per-repository transaction scans/deletes cache revisions together, tombstones the entire refs, revisions and manifest directories, removes empty repository/namespace containers, rebuilds the target catalog and preserves audit for every removed revision. Reconcile and repeat the enumeration for an all-unmanaged request. Parent directories can be shared with other repositories. Use target maintenance. [Purge](../src/hfcache/purge.py). |
| Repair | The transaction downloads to `.store/repair/<txn>/hub`, hashes against the original manifest, stages and reverifies a replacement, switches the per-SHA ref and any applicable current ref, rebuilds the catalog and records retirement under `audit/repairs/`. It **also deletes the implicated canonical cache revision** and removes its isolated cache and staging. The repair journal stays open through grace. Use target maintenance until these phases can be fenced individually. [Repair](../src/hfcache/repair.py). |
| Cache garbage collection | Prune, purge and repair invoke the supported Hub scan and deletion strategy. The scan covers the whole target cache and takes SHAs as arguments. Two repositories may contain the same SHA. Drain downloads, queued complete snapshots, local verification, hash/stage readers and copy/link work before the scan, and hold exclusion through strategy execution. Treat Hub locks, partials, blobs and snapshots as one opaque cache. Local Hub home/Xet caches also require a known physical scope or global serialization. [Hub cache adapter](../src/hfcache/hub.py), [same-SHA prefetch fixture](../tests/unit/test_synchronize.py). |
| Recovery, including command-entry reconciliation | Sync, prune, purge and repair can reconcile journals belonging to a **different repository** before their requested work. Recovery scans transactions and staging/trash/quarantine/repair evidence. Depending on checkpoints it closes or resumes journals, restores or completes refs, manifests, catalogs and prune audit, finishes post-grace retirement, moves evidence into quarantine, and writes a recovery journal/report. A fresh active journal must never be treated as abandoned. Use an exclusive drained target for a proven single-target recovery. Uncertain scope or owner keeps global exclusion. [Recovery](../src/hfcache/recovery.py), [transaction rules](architecture.md#7-transaction-and-crash-recovery-boundaries). |
| Explicit quarantine cleanup | Recheck original and recovery journals, selected transaction and retained content. Rehash both sides before each individual unlink, then remove only freshly proven empty directories. It reuses original terminal evidence and refuses unexplained or unfinished work. Conflict with replacement, retirement, pruning and GC throughout proof and cleanup. Use target maintenance. [Quarantine](../src/hfcache/quarantine.py). |
| Probing doctor, confirmed init and provider transitions | Doctor owns its actual probes. One-time initialization owns the entire target, reinspects it, creates and modes required directories, removes only recognized init remnants, fsyncs and writes the sentinel last. Protected provider validation, mount, unmount and initialization also have their own controller, helper, original-lock and descendant custody. Keep the global barrier through transition, stop proof and reconciliation of effects. [Initialization](../src/hfcache/archive.py), [provider boundary](storage-targets.md#provider-and-trust-boundary). |

Read-only doctor, initialization inspection, maintenance previews and verification
estimates grant no mutation rights. Saved Plan on a managed native target still
proves its private view under the original flock before inspecting cache and
estimating cost. Its SQL attempt and its local lock-holder record are distinct
from archive content. An indexed reader consumes immutable observations. Its
controller-side collector can stage rows, select a new per-target generation
and record health. Those short SQL writes grant no archive effect authority.
[Plan and diagnostics](../src/hfcache/services/commands.py),
[index ingestion](../src/hfcache/read_ingest.py).

## Conflicts between operations

The following are **candidate phase boundaries**. Each whole command still
uses its existing common-lock boundary. Today a single command often spans
both repository work and target-wide work. Preserve whole-command exclusion
until it can finish one phase, join all of its producers and enter the next
phase without upgrading a held lock or acting on stale evidence.

| First operation | Second operation on the same target | Required exclusion |
| --- | --- | --- |
| Sync or exact Verify | Sync or exact Verify | The same repository is exclusive, including different refs/SHAs. Distinct repositories may overlap transfer/hash preparation only under one target owner, within shared budgets and with proved cache isolation. Their target commit sections serialize. |
| Sync or Verify | Prune or purge | Target-wide maintenance drains cache writers and readers and waits for affected publication pins. Automatic prune requests follow the same rule. Preserve an otherwise successful publication when retention must wait. |
| Sync or Verify | Repair | Drain for the canonical-cache scan and global journal/catalog reads. Preserve the exact original and replacement identities during verification, reference switches and grace cleanup. |
| Prune, purge or repair | Prune, purge or repair, including a second invocation | Target maintenance is exclusive. Shared cache scans, catalogs, namespace parents and recovery evidence conflict even when selectors differ. |
| Any cache producer or consumer, including a prepared snapshot | Cache GC | Target-wide drain from before scan until deletion returns and the effect is reconciled. No GC/GC overlap. |
| Scoped preparation or commit | Full Verify, unbounded refresh, quarantine or target recovery | Drain the target. A missing journal binding, unknown original process or ambiguous physical alias expands the hold to the global barrier. |
| Any target work | Provider/identity transition, restore, lock handover | Global drain and protected original-owner proof precede a change in custody. |

A different target ID can name a different archive yet share a quota, local
cache or physical storage binding. Physical identity and policy must establish
independence for each affected resource before work on two targets can overlap.

## Protected control-plane handover

The selected controller can coordinate frozen claims while continuously
holding the original enrolled archive flock. A protected handover acquires
the legacy, worker, startup and archive interlocks, proves the original
cohort stopped, and checks durable work and provider drain. It keeps an
alias of the very same archive open file description before releasing the
transition. An independently opened descriptor cannot take over that custody.
Existing services still require their global command lock before archive
effects. Authenticated claim readiness alone authorizes no archive write.

A native manual-writer installation can commission a separate local
operator socket, approval directory and receipt directory under
`authority.jobs.handover`. The host operator verifies the original API
process against its enrolled unit, then observes its current mode and
revision. A create-once root-owned approval names that observation, the
opposite mode and a bounded expiry on the original boot. The original issuer
rechecks the qualification and peer. Its single database writer drains new
admission and records a digest of the exact approval and both original
directory identities before publishing the pending receipt. That digest
continues to block dispatch after the physical mode changes. Only a durable
matching completion permits its release. Completion identifies the final
mode, original process and remaining dispatch state. Retry delivery with the
original ID and exact approval digest. A lost reply, a different receipt
directory or omission of the operator configuration cannot release an
unresolved database hold. The approval and receipt files remain outside
the database and archive. Pre-existing installations use global execution
by default.

A sole local owner holds a fixed exclusive byte on that inode. Each claim
has its own open file description for its global, target, repository and
optional short commit ranges. Acquisition is nonblocking and ordered.
Target maintenance obtains an exclusive target barrier at entry. Conflicting
commits and different spellings of one repository cannot evade the guard.
The kernel guards create no files on the target and change no lock file
contents. Scope checks and physical revalidation run outside SQL. Only the
in-memory live grant may be checked under a short transaction.

An issued reservation stays with its original attempt on heartbeat loss,
transport failure or ambiguous SQL disposition. An unissued reservation can
be retired after a definitive rollback check. Issued work requires exact
reconciliation and positive stop or join evidence for each admitted producer.
A credentialed worker's pidfd and its original nondelegated cgroup are
independent proofs. A surviving descendant keeps the unit live after the
worker dies. A protected return to global scheduling freezes new claims,
drains the original grants and provider, rechecks the deployment cohort,
and retains the very same original flock across the durable mode change.
The database records both the execution generation and its original controller
incarnation. A replacement opens paused. Returning an empty abandoned mode
to global requires the original controller's kernel birth identity in the
protected stopped cohort, the enrolled original lock and provider registration,
and an empty durable and physical work set. Unresolved grants keep the hold.

## Identity, allocation and ordering

- The repository key includes frozen target ID and archive UUID, repository
  type and canonical repository ID. Resolve an alias once and record its full
  SHA before transfer. Under that key and compatible admitted intent, share
  at most one transfer/publication for the resolved SHA and retain each
  request's own ordering and evidence. Never coalesce across repositories,
  targets, incompatible intents or repair instances by SHA alone.
- A new unique SHA needs a repository-scoped durable generation allocation
  and a fresh publication ID. Repair preserves the original generation and
  uses a new publication ID. The writer derives lifetime order from retained
  publication evidence and paired prune or purge audits. A returning SHA keeps
  its original generation. Conflicting historical assignments hold allocation
  for that repository. Inspect this evidence under repository ownership before
  preparing the manifest. [Retention and repair](invariants.md#retention-and-repair).
- Keep an ordered current-ref intent per repository and the expected prior
  ref. A newer request may deliberately select an older retained generation.
  A retained selection pins the original per-SHA reference, tree and manifest.
  The writer checks the manifest's repository, SHA, instance and generation,
  then rechecks the pinned objects and current reference after the selected
  controller acknowledges the intent. A changed selection holds the attempt.
  Before a switch or replay, compare the active attempt, intent order and
  exact old/new refs under target commit ownership. A superseded attempt
  cannot install current or overwrite newer labels. Compare complete
  Library metadata versions when rebuilding the whole repositories catalog.

  For target-bound Sync jobs, the selected writer uses the sealed SQL job
  admission number for this ordering. A later job that has entered publication
  or selected a retained revision establishes the minimum order for that
  repository and archive. Its original attempt checkpoints survive job history
  expiry. An older attempt that reaches a pointer checkpoint after that point
  gets no acknowledgment to act. Other repositories and other archive UUIDs
  have independent orders.
- Pin `(target, archive UUID, repository type/ID, SHA, publication ID,
  manifest digest)` from selection through the last byte read and report
  merge. Destructive work rechecks pins and the current ref just before its
  first effect. Internal operation pins and the retired-instance grace floor
  of 168 hours apply independently. External read-only consumers retain their
  existing copy/verification/retry contract. [Consumer behavior](consumers.md#5-repairs-the-grace-period-and-retrying).
- Globally serialized execution admits one archive workflow. One Sync can
  use up to `sync.max_workers` file workers (default four) alongside its
  owning thread's hash work. A commissioned scoped issuer charges the
  workflow, transfer and hash slots and remaining byte obligations in its
  selected writer transaction. Each aggregate limit defaults to one and
  can be raised to two in the qualified profile.
  [Concurrency configuration](configuration.md#database-authority-boundary)
  and [decision 184](adr/decision-184.md) specify those limits. Include new cache bytes, copy-mode staging, isolated repair,
  temporaries, reserve and overlapping retention/grace. Unknown or shared
  quota consumes one conservative capacity-domain budget. Recheck live free
  bytes before transfer, copy and publication. Never spend projected GC,
  hardlink or ZFS savings before space is actually available. Release or
  resize reservations idempotently after proven effects.

Each prefetched Sync run owns its allocation guard. It serializes that run's
canonical-cache transfer and copy-mode allocation. The command owner drains
the producer and consumes its snapshots before retention can scan and delete
cache entries. The original flock still excludes other commands and processes
through these effects and the subsequent whole-catalog merge.

The target owner admits work through its maintenance barrier. Acquire only the
declared scopes in the [total order](adr/decision-184.md). Resolve a conflict
by retaining shared target/repository ownership through commit or by
finishing every outstanding effect before requesting a wider grant. A
downloaded snapshot, active run journal and unconsumed staging remain
protected even if the producer has already joined. Drain pins before entry
to exclusive maintenance so their owners can finish.
Unfinished or uncertain effects retain their protective holds. Transaction
journals, staging/trash names, run reports and atomic-write temporary siblings
belong to their original transaction/run at that scope. A unique name gives
one operation a destination. It does not authorize a concurrent scanner to
classify the entry as abandoned. Serialize the target-wide read/derive/write
of both catalogs with commits which change their inputs. Keep transfers and
content hashing outside this short commit section.

## SQL claims, drain and fallback

The serial worker acquires its companion flock before entering the service
flock. Its Started report binds the original device and inode. Both remain
part of stopped-owner evidence. A Sync download receives an explicit preparation
grant for one target, repository, resolved SHA and transaction. Its fresh
context carries the run correlation and a read-only check of live native
target custody. It can open its own publication journal, prepare its private
staging and record download checkpoints. The foreground owner consumes the
prepared snapshot and owns archive publication, maintenance and both catalog
merges, including while SDK file workers run in separate contexts. Journal
creation refuses a previously used transaction ID and preserves its evidence.
Ingestion and Verify hash synchronously with read-only preparation authority.
They can account for bytes read. The owning command handles publication and
verification reports and catalog updates after it receives the hash evidence.

Per-attempt hooks, pinned SHAs, target guard, heartbeat, cancellation, progress,
sequence and pending frame are scoped to the original lease. The worker joins
producers and closes domain callbacks before flushing the final progress and
sending an outcome. The companion flock stays held through outcome or drain
acknowledgement. A late callback cannot change completed progress or use a
successor lease.

Only the selected controller opens the local writer database. Admission,
coalescing, target/spec selection, claim/epoch, acknowledgements, progress,
recovery and finalization use bounded transactions. The worker's authenticated
callback must match the controller/execution, target/archive, job/item,
attempt, incarnation, epoch and message sequence. An exact retransmission
can observe the accepted acknowledgement. A stale callback cannot finalize
a replacement attempt. Indexed-read observation generations and repository
publication generations have independent owners. No database transaction may
wait for a lock, Hub, NFS, subprocess join or provider action.
[Job controller](../src/hfcache/job_controller.py), [target-pinned recovery](jobs.md#recovery-cancellation-and-retry).

Each target remains on one authorized writer host under exact export policy.
Keep the original process-lifetime flock or protected loan, mount/sentinel
proof and effective owner through **all** producer and descendant effects.
A timeout, free flock, stopped client or missing heartbeat leaves possible
blocked NFS I/O unresolved. Preserve claims, pins, reservations and originals
until the original cohort is proved stopped or effectively fenced and the
exact durable journal, manifest, refs and checkpoints reconcile. An observed
publication alone cannot invent a successful report or verification result.

A preparation claim does not delegate its lock descriptors. Effect-bearing
delegation requires separate negotiation with the selected custodian and
positive authentication of the original process that will receive the
descriptors. The recipient verifies the exact original local inode and the
kernel locks on three distinct open file descriptions: the original archive
FLOCK, the sole custodian range and the complete attempt grant. It retains
each through an inaccessible, sealed, private Linux mapping and closes the
descriptors before domain work. The mappings survive controller loss until
the receiving process exits. The recipient must be a single-use enrolled
process. All of its descendants, threads and callbacks and any outstanding
storage I/O belong to the same retirement proof. A mapping receipt alone
cannot authorize work, confirm storage completion or release an allocation.

### Native effect slots

A separately commissioned native writer supervisor retains the original
`writer.lock` for every target it serves. The verifier supervisor retains
`verifier.lock`. Each supervisor starts a fixed cohort of single-use
sessions with the protected worker entry's `--effect-slots` option.
Ordinary native workers keep their existing service entry. Each slot holds
the original shared companion from planning through prepared receipt or
drain. A writer supervisor accepts only the original slot on its local
owner socket and obtains a fresh acknowledgement from the selected
controller on the writer endpoint. The controller independently checks
both process births, private namespaces, unit inodes and invocations,
qualified executable and original role locks. The supervisor runs under a
local read-only filesystem policy with a narrow exception for its listener.
Only an authorized slot can open its pinned target for preparation. Scoped Sync
accepts at most 4,096 file entries and 8,192 total upstream tree entries, including
directories, with a 4 MiB limit on retained member and ancestor path bytes.
The first excess entry ends scoped listing and requires exclusive planning. The worker checks the original planning
ticket before listing, after each 64 entries, and on completion.

The controller records each direct helper's immutable identity and phase
before sending its three original descriptions. The transfer helper
receives a repository transport and a bounded output channel. The hash
helper receives the completed read-only spool. The foreground verifier
keeps the original per-SHA reference, manifest and tree descriptors from
the ownership checkpoint through the joined read and sealing of its
preparation receipt. The helper receives that tree descriptor and exact
manifest. A replacement at any of those paths, including a byte-identical
manifest, leaves the original reservation held for reconciliation.
Fixed subprocess entry points inspect
inheritance before runtime imports and install the phase's syscall and
filesystem restrictions before touching payload data. A positive join
requires the original pidfd, empty session/process group and exact durable
leaf receipt. An uncertain leaf or callback keeps its reservation and
requires wider recovery. The commissioned slots share the supervisor's
original nondelegated role unit. Healthy retirement drains the bounded
cohort, stops that original unit and checks deletion of the pinned
cgroup before releasing conflicts. Keep the writer supervisor until the
separately enrolled verifier slots have drained. A prepared receipt binds the closed workspace or
the verifier's measured result to the original plan. Publication, catalog
mutation and whole-target maintenance need their separate ownership.

If the selected SQL writer loses its recovery or capacity-retirement reply,
the original controller checks the committed records while it still holds
the archive interlock, reservation and enrolled observer's pidfd and cgroup.
It compares the original recovery ID, scope, stop proof, fence and decision
bytes, and confirms the matching retirement revision before freeing conflicts.
An unavailable local reader keeps these originals held. A mismatched record
or loss of that original custody leaves the attempt fenced.

#### Commissioning a disposable native effect cohort

The Root commissioning entry is `python -IB -m hfcache.job_effect_enroll
authorize` in the selected installed capsule. Supply the protected
`--bootstrap`, `--qualification`, `--execution`, `--storage-policy`,
one or more approved `--spec-file` inputs, `--writer-unit`, `--role-unit`,
`--role` and the original `--slot-pid`. Supply the independent source
holder's `--guard-unit` and `--guard-lock`, the actual
`--uid-allocator-unit`, its independently qualified original
`--uid-reservation` receipt, and every `--activation-unit` and
`--legacy-user` covered by the protected deployment qualification.
The original launchers, UID allocator and qualification must already
provide the exclusive host activation boundary. Each listed unit's
Root-owned qualified fragment must inhibit its next start with
`ConditionPathExists=!<provider-state-directory>/effect-inhibit-<execution>.json`.
The original UID allocator may instead use the single negative
`ConditionPathExistsGlob` for `effect-inhibit-*.json` in the same
protected state directory. That unit starts before the execution ID
exists. Commissioning checks the manager's loaded condition and its
original qualified fragment.
The Root source holder must remain in its manager-reported unit. The stock
system storage broker can move its original MainPID into the unit's direct
`broker` cgroup. Enrollment checks both nondelegated directories, the
isolated MainPID's membership and the original group inode before each
receipt. Both directories must lie outside the worker cohort.
The Root source holder must keep its actual local exclusive FLOCK in an
independent nondelegated unit. The protected provider state directory must
reside on a persistent local filesystem.

The native observer reopens the kernel lock listing if unrelated lock
activity obscures the enrolled grant. It requires a fresh positive match to
the same owner and inode. If the observer still refuses, retain the original
process, lock and admission hold and inspect the protected case evidence.

Commissioning checks live unit invocations and the installed capsule. It
matches the original dedicated UID issuer's invocation, live process,
credential vector and nondelegated cgroup to the independently qualified
reservation, archive inode and cohort. It observes host target traversal
using that UID and each actual legacy user's UID and groups,
requires permission denial or a read-only target, checks host mount
identity and refuses an unexplained writable alias. Before any pin
donation it publishes the original denials, restart inhibitor, activation
certificate and per-slot enrollment in the protected provider state
directory. A missing original, changed mount, existing mismatched receipt
or changed artifact closes admission. Retain all four receipts and the
independent UID/launch hold across unknown work, process death and restart.
A later host observation or a quiet NFS client supplies no completion proof.
The external holder retires the one-use deployment only after the protected
return to global operation, original process/descendant joins and physical
reconciliation. Installed qualification must independently exercise this
inhibition with real legacy credentials and the actual selected export.

When provider validation needs temporary service-account search permission,
place the grant on a Root-owned local parent in the disposable reservation.
The role jail projects each authorized target below its own traversable
ancestry. Before enrolling workers, retire both original validators, hold
the original interlock and remove the temporary grant. Before and after
removal, inspect each legacy task's descriptors, working directory, root
and mappings for retained access. Pin each handle with `O_PATH` while
reading its path and mount ID. A descriptor number reused before it can be
pinned requires a bounded fresh inspection of the same task and credentials.
Retain all observed mount IDs across inspections. If a complete inspection
remains unavailable, keep admission closed. Prove host denial and access in
the private role views with their actual credentials. Keep host access closed
throughout admission and drain.
The [installed fixture procedure](../tests/fixtures/cnc005/README.md#close-host-access-before-enrolling-the-workers)
records the protected inputs and sequence.

Serial execution is the default. A protected switch in a commissioned native
cohort must pause new admissions and claims, stop activation, drain the actual
writer, verifier, provider/borrowers and all descendants, and reconcile original
jobs, operations and archive effects. Validate protected mode selection and the
original lock inodes and target binding while custody is continuous. Begin
admission in the selected mode only after its owner is established. Preserve
the selected database, queued intentions, epoch high-water, reservations,
pins and published identities through fallback. An unresolved owner leaves
the transition paused. A legacy binary, replacement lock file or second writer
host cannot provide that handover. Deployment and enabled concurrency require
separate installed acceptance and operator authorization.
[Drain and recovery](jobs.md#execution-and-recovery-boundary),
[target lifecycle](storage-targets.md#disable-or-retire-a-destination).

On a commissioned issuer with a restricted proc filesystem, an independently
enrolled Root observer performs the hidden original-process and host-mount
checks. Its fixed installed service accepts one bounded request from the
original selected issuer on a protected local Unix socket. Each request
names the selected execution, boot, immutable activation and inhibitor
digests, optional enrolled target and a fresh challenge. The observer
uses only protected local enrollment, the kernel host mount table, the
original cgroups and the actual original guard. It returns a challenge-bound
receipt after revalidating the original peers and complete target alias
inventory. The issuer independently checks both original pidfs objects,
the live guard FLOCK and same-UID allocator. The observer provides no
target paths, descriptors or operation authority to the caller.
At startup the observer qualifies PID 1's original namespaces around opening
its read-only kernel mount table. After confinement it reads this live table
and a freshly opened PID 1 table on both sides of each projection check.
An unstable or different table keeps admission closed. Preserve the original
observer when diagnosing an unanswered challenge.
The optional `--witness-unit` and `--witness-socket` enrollment arguments
must identify the original Root service running the installed
`hfcache.job_effect_witness` module with `--bootstrap`, `--execution`
and `--socket`. The observer creates its own Root-owned socket with mode
0660 and the dedicated service group. Its parent must be a protected local
directory. The kernel restricts the observer's filesystem access to local
read-only control inputs, read-only kernel metadata and removing the local
socket. Its unit and executable must be in the existing qualification.
The publisher retains the original issuer, observer and holder pidfs
identities with the exact selected execution and original socket inode.

Before accepting a leaf's joined result, the issuer observes the original
pidfd signal and the disappearance of its process group. A restricted
issuer also asks the enrolled observer to check the leaf's complete
session in the host PID namespace. The fresh reply binds the original
parent, leaf, phase, attempt, plan and target to that observation. Missing
membership or a remaining session member keeps the reservation held.
The qualified worker unit must still retire before recovery can release
the conflicting ownership.

For a bounded native effect cohort, each original process enters its
installed role's Landlock rules at its own PID. Linux resolves the role's
`/proc/self` rule when that process installs it. Its own live lock fdinfo,
process identity and mount table must remain readable for the lifetime of
the original actor. Other roles' proc files remain inaccessible. Before
the role starts, the immutable, capability-free launcher constructs one
direct slot per configured position and a single direct helper for each
allowed phase. The launcher accepts only the protected unit's fixed role
and capsule command. It opens no archive or credential source. Every
branch executes the original setpriv policy before importing the product
or communicating workload data. Unused helpers wait on private, single-use
parent channels. The slot joins every helper on exit. A commissioned role
authenticates a registered peer against the original kernel pidfs object
from protected enrollment. The issuer independently verifies the live full
process, fixed command, original cgroup, private mount and role interlock.

Before starting a qualified effect role, provision a local
`effect-role-enrollments` directory inside the protected provider state.
Root owns it with mode 0750 and the dedicated service group. Bind only
this directory read-only at
`/etc/hfcache/storage-provider/effect-role-enrollments` in both worker
roles. Provision a private 0700 `effect-owner` directory belonging to the
service UID and GID under the role instance directory. A shared directory
may be bind-mounted there in both roles. Only the writer's profile can
create and remove sockets in that directory. The canonical renderer adds
the v4-only rules and read-only receipt projection when passed the
versioned `--effect-launcher` and bounded `--effect-slots`. Keep the
role's unrelated SQL, control state, credential and opposite interlock
masks. Its proc policy includes the kernel lock table and its own proc
directory. On a fresh canonical installation with service group `hfcache`,
create both directories under the qualified parents during protected
provisioning, before activating the roles.

```sh
install -d -o root -g hfcache -m 0750 /var/lib/hfcache-storage-provider/effect-role-enrollments
install -d -o hfcache -g hfcache -m 0700 /run/hfcache/instances/effect-owner
```

The role namespace must have a directory at the fixed public mount
destination. A fixture uses its qualified private locations and dedicated
UID and GID. Preserve existing case evidence and the persistent inhibitor
when reprovisioning a runtime directory after boot.

The Root installer publishes the original slot enrollment, then a
byte-identical capability-free receipt in the projected directory using
single-publication, fsynced files. The issuer compares both copies on
admission and the role authenticates peers against the protected projected
record. Retry an interrupted publication with the same original process
and immutable inputs. Retain both records with the unit, UID and case
evidence through physical reconciliation. They can be removed with the
retired case after return to global ownership. A changed or missing
record closes new admissions.

The enrolled writer's single CA input comes from its protected unit.
The canonical CentOS CA bundle symlink resolves to the system's protected
extracted PEM. A site-specific plain CA must be a Root-owned file in the
qualification artifact inventory. Enrollment binds its resolved inode
and content digest. The original writer checks that binding before
planning or arming physical work. It loads the authenticated PEM from a
close-on-exec, kernel-sealed anonymous file, retains that file through the
joined workflow, then restores the unit environment. Offline helpers
receive no CA setting or certificate descriptor.

A writer commissioned with `native-scoped-publication-v1` binds its Root
enrollment and original kernel-pin challenge to its joined preparation. Before
opening its run journal, the writer checks unfinished journals against the
original issuer's live attempt inventory. If that inventory changes during
the read, the writer repeats the scan up to a total of three scans, using the
same request and target validation. The refreshed inventory must account for
any newly observed unfinished journal. An unexplained or inconsistent journal,
a changed target validation, or continued inventory changes stops the attempt
before it opens its run journal.

Before using the canonical Hub cache the writer obtains a version 5 adoption
permit from the same issuer. The issuer checks both positive leaf joins,
records the receipt under the original active allocation and returns its digest. The
worker uses the SDK with an in-process transport restricted to the frozen
repository, SHA and joined byte ranges. It reopens the snapshot through the
public offline API and hashes the landed objects, including cache hits.
The issuer confirms the original publishing checkpoint before granting the
target commit range. The worker renames the tree and installs the manifest
and both references while the issuer holds that range. It builds and hashes
the derived catalog outside the range using a complete current Library
snapshot from the original issuer. Both the sample digest and target
publication version must match under the range before the swap. A newer
version requires a fresh sample of the files and Library labels. The issuer
advances that version when it acknowledges each completed reference or catalog
commit, so a sample taken during a reference commit is stale by the time it
can acquire the range. A lost acknowledgment keeps the original kernel lock
held.

The writer completes the original run journal and report. The independent
stopped-attempt reader verifies the published tree, manifest, both references,
run report and original joined receipt. Release also requires the issuing
controller's original worker, leaf and observer retirement evidence. Missing
or conflicting evidence keeps the allocation and target ownership held.

A separate slot service runs one foreground attempt and its fixed phase children
in one nondelegated systemd cgroup. The stable role supervisor retains its original
instance lock and control socket in a different unit. Commission the slot from
its actual manager MainPID, private mount projection, original pidfds and protected
fragment. A numbered slot belongs to that supervisor and its selected execution.
Retirement requires deletion of the original slot cgroup and an independent
observation of the original attempt. For a separate slot the selected controller
keeps the original repository and target kernel ranges, activation fence, stable
role locks and provider registration throughout that read-only inspection. Both
copies of the original slot enrollment and the observer's independent grant must
still match. A newer process in the same numbered unit waits for the original
allocation and physical reservation to retire. Replacement workers require fresh
enrollment.

For automatic replenishment, render the stable role with `--effect-unit supervisor`
and each separate slot with `--effect-unit <role-unit-basename>-slot-<number>.service`.
Include both fragments, the effect launcher, the independent read-only observer
template and its ioctl launcher in the protected qualification. Apply the persistent
activation inhibitor to the stable role owners and the dedicated UID issuer. The
numbered slots and observer instances need to start under that same execution.
Set `--effect-slots` to the same count on the supervisor and each numbered
unit. Two simultaneous seats require count `2` with seat numbers `0` and `1`.

For a publication writer, invoke the same commissioning entry with `run-seat`,
`--profile native-scoped-unit-publication-v1`, the zero-based `--seat`, the
private writer `--controller-socket`, and the qualified `--observer-template`
(such as `hfcache-job-recovery@.service`). Supply the original running slot PID
and the other commissioning inputs above. One Root process per numbered service
keeps its original API, role and execution. After the original producer exits and
its cgroup is deleted, that process commissions an independent observer for the
exact attempt. Only a fresh reply from the original API confirming the same SQL
retirement and release of all original physical reservations permits the next
activation. A paused or draining execution stops replenishment. A missing receipt,
changed input or unresolved recovery leaves that seat held for its original owner.

For a disposable transfer qualification, start the fixture Hub on the HTTPS
endpoint in the installed writer configuration. Check the selected repository's
metadata with the case certificate before submitting a Sync.
See the [installed workload procedure](../tests/fixtures/cnc005/README.md#start-the-fixture-hub).
