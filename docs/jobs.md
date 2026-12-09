# Durable jobs and editable Library authority

This reference specifies the database authority profile, selected only through
the qualified [authority transition](database-authority.md). The default legacy
profile retains TOML and receipt admission until that transition. Existing legacy
workflows remain in the [Library guide](web-ui/library.md),
[configuration guide](web-ui/configuration-and-tags.md) and [original-job recovery
reference](job-recovery.md). No migration or schedule activation is implicit.

## Save and Sync

In the database authority profile, Save commits validated Library intent and its
resource version. It does not contact the Hub, size content, initialize storage,
install TOML or delete published content. Repository identity, desired revision,
enabled state, normalized tags and declared dependencies are editable product
intent. A stale expected resource version returns a conflict and preserves both
the draft and installed version. Different resources may be edited independently.

Sync accepts a durable job using the saved resource versions. Save and sync
commits Save first and clearly reports a later admission refusal without losing
the saved entry. Each job freezes selected enabled entries and nonsecret policy
values. Subsequent edits cannot retarget it. Resolution records one exact SHA per
item before transfer. Automatic retries reuse that SHA; a new Sync can resolve a
new upstream head. Removing or disabling an entry never deletes publications.

Normal Jobs list/detail/reconnect reads come from the authenticated server. Local
browser storage is optional and cannot gate new admission. Closing a tab or
losing connectivity stops observation only. A fresh authenticated session lists
the same job IDs and retrieves their current authoritative outcomes.

## Admission and identity

For a job admitted through `/api/v3/jobs`, reconnect in the browser's [Jobs
view](web-ui/operations.md#reconnect-without-replay) or use the [v3 job reads
and actions](api.md#target-aware-durable-job-requests). The CLI commands below
use `/api/v2/jobs` and apply to jobs admitted through those original routes.

For one of those jobs, reconnect with `jobs list`, `jobs show JOB_ID` and
`jobs watch JOB_ID`; no local browser handle is required. `jobs outcome JOB_ID`
reads compact item/attempt provenance even when no whole-job original result is
available. A completed metadata read does not imply domain success.

To stop work, a writer records `jobs cancel JOB_ID`. Queued cancellation is
atomic. Running work remains requested until safe stop and effect proof; an
already committed publication can complete successfully. Preserve the action key
and use `jobs cancellation-lookup KEY` after an uncertain reply. Closing the
observer does not record cancellation.

For a terminal failed Sync with validated failed-item evidence, use `jobs
retry-failed JOB_ID`. The child contains only those historical failed entries
and original SHAs; its parent and successful siblings stay unchanged. Recover a
lost reply with `jobs retry-lookup KEY`. A fresh Sync expresses a new latest-head
intention. The [CLI reference](cli.md#jobs) defines output and original-result
exit behavior; [recovery](recovery.md#reconcile-a-database-owned-job) covers holds.

One FULL-durability SQL transaction commits the validated immutable specification,
principal-scoped idempotency binding, job/items, initial state and first event.
Only then may the server acknowledge acceptance. A lost response is resolved
using the same key and request: it returns the existing job. The same key with a
different canonical request conflicts. The original routes use the `jobs-v1`
namespace. Target-aware Sync, Plan and Verify use `jobs-v2`. Basic identity includes the stable protected subject; bearer
identity remains its authenticated credential class. Tokens and raw keys are not
stored. Whole-library read authorization does not imply individual attribution.

Compact bindings survive verbose-history retention. Preserved legacy namespaces
and permanent fences never become new-job admission. A route/digest without a
validated executable specification cannot be reconstructed into work. Optional
coalescing requires identical scope, resource versions and desired policy; display
names alone are insufficient. Capacity refusal cannot evict unresolved evidence.

The closed command vocabulary covers sync, saved-intent plan, verification,
diagnostics, catalog refresh, and explicit maintenance preview/apply operations
(prune, purge, recovery, quarantine and repair). Preview never grants later apply
authority. Archive initialization remains a protected deployment operation and is
excluded from resumable jobs. Host helper operations and deployment configuration
installation are also excluded. Compatibility command routes delegate to the
selected admission owner or refuse unsupported operations; none may silently
retain a second admission lane after cutover.

### Transactional Library-job admission

The SQL admission adapters cover Sync, saved-intent Plan and exact-revision Verify. They require
the controller-owned Library/job services; deployment selection and execution are
separate requirements. Other commands in the closed vocabulary above must refuse
until their typed adapters are implemented. No job is executed merely by admission.

On the target-aware job routes under `/api/v3/jobs`, Sync and Plan resolve the
saved destination of each selected Library version. Select entries with one
destination per job. An empty selection includes all enabled entries and obeys
the same rule. Verify names a target, immutable revision selector and exact
publication ID. These requests use `schema_version=2` and
`namespace="jobs-v2"`. Each admission freezes the target ID, archive UUID,
storage specification version and digest alongside the existing Library and
policy versions. Retry retains the parent's storage specification and resolved
SHAs. A disabled target can still be inspected through its accepted job key.
New target-aware work requires an available worker of the corresponding role.
At execution, Verify checks that the target's retained revision reference for
the requested SHA still names the admitted publication. If a repair has since
replaced that publication, Verify refuses the request. Existing consumers can
continue using their previously issued locator during its retention period.

On the original routes under `/api/v2/jobs`, base requests explicitly identify
schema1 and `namespace="jobs-v1"`. Guarded Sync
also accepts the exact schema2 version-precondition shape in the
[API contract](api.md). Its complete input participates in key hashing;
after checking saved versions, execution retains the existing normalized schema1
request and immutable captured values. A new coalesced binding must pass the same
current read-set guard. Existing schema1 keys/specifications remain unchanged.
Canonical
request hashing includes the fixed command and normalized request, separately from
the frozen execution specification. Object ordering and selector ordering do not
change the normalized request. Matching bindings are observed before looking up
current configuration or checking fresh capacity. A changed request conflicts even
if its eventual selected repositories would happen to agree.

Capture selected enabled entries in configuration order, policy, the protected
default-target identity and all configured repository IDs used for dependency
annotations, including disabled entries and both repository types. Declared
dependencies remain warning metadata; they never expand the execution selection.
An explicit selection contains at most100 entries. An omitted selection means all
enabled entries and refuses if that complete set exceeds the bound or is empty.
Managed-membership capture is bounded to10,000 configured IDs; oversized
specifications refuse without creating a binding or partial job.

A coherent SQL read snapshot may be validated outside its lease. The admission
transaction must then compare its complete read set: current immutable entry
aggregates and versions, exact selection and managed-ID membership, policy and
bootstrap/default-target bindings. Only matching values can create the job,
specification, items, binding and first event together. A mismatch commits nothing
and returns a resource conflict. It must not retarget the already validated intent.

Coalescing is limited to identical principal, normalized executable request and complete frozen
intent while the original job remains queued, uncancelled and unclaimed. Every new
key gets its own durable binding. Once execution begins, a fresh Sync is distinct
and can resolve a newer upstream head. Same-key observation remains independent of
coalescing and works when fresh capacity is exhausted.

Schema1 and guarded schema2 callers can join the same queued work when the current
guards hold and their complete frozen schema1 execution intent agrees. Their
complete caller requests still have distinct binding digests: changing an existing
key from schema1 to schema2 conflicts even when the resulting work would agree.

Finite limits cover pending jobs, retained specifications, binding count and bytes.
Never evict bindings or unresolved jobs to admit more work. Compact terminal
summaries and permanent bindings outlive verbose events/results; expired history
is explicit and cannot turn an old submission into new work. Exact-ID/list/history
reads use whole-library reader authorization; key lookup remains principal scoped.
Basic attribution is its stable protected subject, while bearer attribution is a
credential class. Neither is a per-repository access-control rule.

## Lifecycle and outcome

Job states are `queued`, `running`, `cancel_requested`, `needs_attention`,
`succeeded`, `failed` and `cancelled`. The last three are terminal and immutable.
Queued work may be cancelled transactionally before claim. A durable cancellation-request latch survives recovery/attention transitions and
is cleared only by terminal classification. A running cancellation
is a request until actual safe stop is proven. Work already published may finish
successfully despite cancellation. Partial completed items remain visible.

Items pass through `queued`, `resolving`, `transferring`, `prepared`, `publishing`
and `reconciling`. Each item ends `succeeded`, `failed` or `cancelled`, or is held
in `needs_attention` when evidence is ambiguous. Prepared/publishing items must
reconcile exact effects before cancellation or outcome classification. Reconciliation
may classify an item cancelled only with stopped-owner and no-publication proof. A failed
item does not erase successful siblings. The parent fails if any required item
fails; warnings alone preserve success with warnings in the domain Envelope.

Attempts are internal: `claimed`, `running`, `stopping`, `stopped`, `succeeded`,
`failed` or `uncertain`. A lease deadline, lost socket or expired epoch proves no
external termination. New attempts require proof of prior-owner stop or effective
fencing. Recoverable uncertainty is reconciled by the server; unresolved ambiguity
holds only the affected scope as far as the evidence permits. Explicit Retry
failed items creates a linked new job with original versions and resolved SHAs;
it cannot mutate a terminal job or implicitly sync a newer head.

Persist the prepared target/publication/manifest/reference/epoch evidence before
publication. Filesystem journals continue bridging artifact and SQL commits.
Published-but-unrecorded work is adopted only by exact evidence matching; never
republish blindly. SQL completion cannot invent verification or host effects.
Outcomes retain original domain Envelope, exit code, run ID, transaction IDs and
report identity. Progress text cannot establish terminal success.
Verification findings, verification outcome and exit classification must agree:
clean verification exits0; findings mean failed verification and exit40.
Contradictory worker evidence retains the original result and an attention hold,
without inventing a terminal success or failure.
Error-bearing Envelopes, reports or repository results cannot establish success;
ordinary warnings retain their documented successful classification.

Progress events have monotonically increasing per-job sequence IDs, actual phases
and measured units; unknown totals stay unknown. Attempt/epoch/sequence validation
rejects stale, duplicate or reordered reports without regressing terminal state.
The finite REST feed returns a resync requirement after a retention gap. Clients
reload current job state and can poll when the feed is unavailable. MCP remains
the same fourteen read-only tools.

### Read progress and reconnect

Measured transfer is the supported SDK transfer counter, accumulated from positive
increments. It includes repeated transfer work and is not NIC/TLS traffic, logical
repository size or the existing download estimate. Reconstruction, cache reuse,
file-count bars and rollback adjustments never invent transferred bytes. The SDK's
display total is artificial, so transfer totals remain unknown.

Verification progress counts bytes actually read for content hashing, including
partial reads before an error. It excludes manifest/catalog hashing and shared
objects that were not read again. It does not mean those bytes passed integrity
checks. During work its total remains unknown. A successful complete hashing
scope can declare its exact final read total, including zero; that fact does not
establish publication or job success. Transfer and verification remain separate
per item, including when prefetch overlaps hashing another item.

A scoped Sync reads the joined spool and independently hashes the landed cache
objects. Both reads contribute to the same item's verification progress. The
cache pass combines the joined receipt's measured hash bytes with its own
actual reads when declaring the final total.

Byte counters use canonical decimal strings from 0 through 18446744073709551615
on the public and worker transports and in SQL. Do not convert them through a
floating-point number. Totals are explicit null until supported; counters are
monotone within an attempt, and a known complete total cannot later change.
The worker keeps only the latest 200 item/metric values. At its heartbeat tick it
sends dirty measurements or a heartbeat, avoiding duplicate traffic. Phase and
outcome boundaries flush the relevant measurements immediately. Only final
outcome waits for all producers; preparing one item does not stop another item's
valid prefetch. Counters/heartbeats remain subject to the bounded attempt ledger;
capacity loss preserves ownership rather than permitting an unrecorded continuation.

Fresh worker hello/claim messages explicitly require progress and recovery protocol
version 1, and each lease carries its approved frozen attempt selection.
Unsupported component pairs refuse before dispatch. Existing attempt reports and
their stored acknowledgements keep their original shape, permitting exact pending
report observation across this additive telemetry upgrade.

Use the current job/progress snapshot to resume observation. The finite event feed
contains a bounded retained suffix; a retention gap, expired history or changed
execution identity requires a fresh snapshot. Reconnect never submits the action
again. Stream keepalive comments describe the connection only; the snapshot's
last accepted worker heartbeat describes the executor's recorded activity, and an
overdue heartbeat still cannot prove termination.

The server retains at most 256 public events/1 MiB per job by validated prefix
pruning. Permanent admission/key identities, attempt/effect evidence and compact
outcomes remain independent. Unknown/corrupt event evidence is preserved and
refuses pruning. Verbose terminal-history expiration validates its complete
retained suffix in bounded pages, rather than treating one 100-event page as the
whole history. Stream clients can use authenticated JSON polling when streaming
is unavailable. Final status/result comes from the committed original outcome;
progress messages and a counter reaching its total grant no terminal authority.

Verbose expiration validates the entire eligible batch before deleting any
member, then compares the complete approval again in one transaction. A changed
or unknown member preserves the batch. Historical known outcomes without claimed
attempt records retain their original validation and retention rules; they do not
gain invented worker proof. Cancellation before execution can legitimately have
no domain result. The new original-result route requires its sealed attempt and
committed evidence and refuses an unproved historical result rather than
fabricating a replacement.

#### Advanced event observation

REST supplies progress snapshots, ascending event pages, finite server-sent event
connections and the original committed result. A cursor binds job identity,
logical execution identity and sequence; `unclaimed` identifies the period before
any execution owner registers. A controller restart preserves that logical
identity. Fenced restore must rotate it before resuming work, so an old cursor
cannot skip events on a restored history branch.

Each stream admits independently of ordinary metadata responses: 16 concurrent
connections, no waiting queue, 30 seconds absolute lifetime, 5 seconds per send,
one-second polling and ten-second comment keepalives. Pages contain at most 100
events/256 KiB; each stream sends at most 256 events/1 MiB. Snapshot and resync control
frames do not advance the event cursor. Stream closure is an observation boundary.
No SQL snapshot, metadata lease or credential-registry lock spans a network wait.
Privacy proof is rechecked before each frame; shutdown stops admission and joins
stream work before closing the metadata/database owners.

These limits also bound a proxy that keeps its upstream open after a browser
disconnects. The existing Caddy streaming configuration remains unchanged; see
[server streaming](server.md#durable-job-event-streams) and the
[API event contract](api.md#durable-job-progress-and-events).

### Allowed transitions

Self-transitions are duplicate observations, never new state changes. A terminal
state has no outgoing transitions. Each allowed transition also requires the
owner's attempt/epoch, cancellation and effect proofs; this table grants none.

| Job state | Allowed next states |
| --- | --- |
| queued | running, cancelled |
| running | cancel_requested, needs_attention, succeeded, failed |
| cancel_requested | needs_attention, cancelled, succeeded, failed |
| needs_attention | running, cancelled, succeeded, failed |

| Item state | Allowed next states |
| --- | --- |
| queued | resolving, failed, cancelled |
| resolving | transferring, reconciling, failed, cancelled, needs_attention |
| transferring | prepared, failed, cancelled, needs_attention |
| prepared | publishing, reconciling, needs_attention |
| publishing | reconciling, needs_attention |
| reconciling | succeeded, failed, cancelled, needs_attention |
| needs_attention | resolving, transferring, reconciling, failed, cancelled |

| Attempt state | Allowed next states |
| --- | --- |
| claimed | running, stopped, uncertain |
| running | stopping, succeeded, failed, uncertain |
| stopping | stopped, succeeded, failed, uncertain |
| uncertain | stopped, succeeded, failed |

The controller resolves unknown attempts before a replacement claim. In attention
recovery, a persisted cancellation request must be honored at the next proven safe
boundary. Failed-item retry derives frozen configuration and resolved item records
from the original job, never from caller-supplied replacements.

A known command failure before an item starts may classify it failed directly
from queued, retaining its null unresolved SHA. A retained revision can enter
reconciliation from resolving with exact publication/reference evidence and no
transfer phase. Neither transition invents work; both require the accepted outcome
or checkpoint and the controller's effect checks.

## Execution and recovery boundary

Only the controller opens SQL. A worker receives a closed typed command and
frozen nonsecret values through authenticated bounded internal IPC. It cannot
select arbitrary paths, URLs, credentials or shell commands. Protected bootstrap
binds the existing archive UUID/root, endpoint trust, credential source, listener,
database location and worker peer. Fresh execution permission is revalidated;
freezing intent does not freeze authorization. The credential-free, no-IP private
verifier remains separate. All archive workflows retain global mutation exclusion.

Automatic retries cover only proven safe idempotent steps at frozen SHAs after
prior-owner stop. Destructive maintenance and transmitted protected external
effects require their exact existing evidence/reconciliation rules. A generic
retry cannot replay them. See [archive recovery](recovery.md) and
[protected host effects](host-administration.md).

### Claimed execution and worker roles

The SQL executor starts paused. A trusted controller resume permits short claims
from committed queued jobs, with one active archive workflow across writer and
verifier roles. A claim freezes an attempt ID, domain run ID, ownership epoch,
worker incarnation and configuration fingerprint. Claimed, running, stopping and
uncertain attempts all occupy that slot. Queue coalescing ends at claim. No public
HTTP request spawns a process or retains the executable command in a callable queue.

The writer role runs Sync and saved-intent Plan. Revision verification has a
separate typed admission scope and runs only in the credential-free offline
verifier role. It does not grant the verifier Hub or general writer authority.
Other scopes/commands remain refused until their closed adapters are implemented.
Legacy verification IPC and its exact recovery remain a separate namespace.

Protected Unix peers authenticate each role before claim. Every subsequent message
is bounded and binds controller/execution identity, default target/archive, job,
optional item, attempt, epoch and monotonic sequence. An attempt capability is
separate from REST, MCP and Hub credentials; only its digest is stored. Persist
accepted message identity and acknowledgement together with its SQL transition.
An exact duplicate observes that acknowledgement; changed duplicates, sequence
gaps, stale incarnations and cross-attempt reports cannot change state. Backpressure
never authorizes unrecorded transfer or a replacement worker.

Workers materialize only admitted entries and policy against their protected
bootstrap. The operational configuration fingerprint describes those actual frozen
values; the job intent digest separately records resource versions, complete
managed-ID warnings and request identity. Use the same operational fingerprint in
domain reports, publication journals and retention records. Keep original desired
revisions in provenance while retries resolve facts against once-recorded SHAs.

Sync acknowledges the resolved SHA before retained-revision handling, capacity
planning, transfer or any current-reference update. This applies to serial and
queue-ahead paths. A lost checkpoint must stop and join the producer; continuation
policy cannot swallow it as an ordinary repository failure. Verify acknowledges its
exact publication identity before hashing. Neither callback holds a SQL transaction
across archive or Hub I/O.

Native revision Verify follows decision 184. It hashes outside the target
commit range. The original issuer records the authenticated joined hashing
receipt in SQLite when it first supplies a verification-catalog sample. The
worker rebuilds the report and catalog, then holds the target commit range
only to recheck that sample and write both artifacts. A changed version
returns `resample` before either write. The issuer acknowledges completion
only after the commit guard receives the worker's applied confirmation.
Stopped recovery uses the retained receipt to reconcile interrupted writes.

Catalog labels are a separate complete, bounded current-Library metadata snapshot.
It contains actual identity/version, enabled state, desired revision and tags; it
cannot replace execution configuration or its fingerprint. Complete frozen bare
managed IDs determine dependency warnings only. Never invent unselected repository
configuration or treat a partial metadata snapshot as the whole Library. If the
complete metadata cannot fit the execution bound, retain the queued job and refuse
that claim truthfully; no partial catalog rewrite or execution begins.

In globally serialized execution, a restarted controller can reconnect an
eligible original worker and acknowledge its exact pending report. If the
connection drops between an acknowledged report and the following
cancellation check, the original worker can repeat that
read-only check within its existing retry budget. Each attempt validates the
protected socket, peer, original execution scope and capability. The next
checkpoint waits for a valid reply. A peer may also close the connection
without sending a refusal. An empty reply grants no authority to proceed. An
invalid frame or exhausted retry budget stops work under the existing
uncertainty procedure. Socket loss and an expired heartbeat or lease leave
process lifetime uncertain. They cannot release the active slot. Controller-validated kernel/process and
descendant evidence, plus required artifact reconciliation, precedes any replacement.
Workers retain the archive lock and independent companion lease through joined
execution. Drain stops new claims while preserving active reports and ownership.
During an ordinary dispatch drain, a native effect slot that already confirmed
its original phase can finish its sealed preparation under the same capacity
checks. An unconfirmed slot cannot start its first phase. Cancellation or a
protected lock handover stops further allocations and helper starts. Joined
helpers can still report their original completion evidence.
The companion remains held while the original outcome or drain is acknowledged.
After the command joins its producers, the worker seals its domain callbacks
and takes its final progress snapshot before sending the outcome. Reports and
pending retries remain bound to the original attempt throughout worker reuse.
Worker processes receive no database paths, mounts, descriptors or SQL capability;
deployment selection requires tested path/mount/credential separation as well as
source-level isolation. These components do not themselves enable deployment.
The lease carries its recorded attempt state and message sequence. A fresh worker
may begin only a claimed attempt with sequence zero; it cannot reconstruct an
already-started execution from an observed lease. The existing client can resend
its exact pending frame after reconnect without executing the command again.
Before receiving a lease or sending a report, the original worker may retry
hello/claim within a bounded deadline against the same protected binding. A lost
committed grant observes that worker's claimed/zero-sequence attempt; a changed
binding or already-started attempt cannot become a fresh dispatch.

### Scoped preparation peer

Decision 184 reserves private version 3 for read-only preparation under the
selected controller's retained original archive flock. An explicit scoped
peer discovers the custodian over its existing authenticated role socket.
The peer checks the kernel socket process, boot and start identity, selected
execution, protected policy and selection digests, private mount namespace
and the enrolled device and inode of the original exclusive flock. The
controller independently checks the registered peer, role and current
transition before granting a single repository on one frozen storage target.
A grant names the attempt and epoch, worker incarnation, target specification,
repository, item ordinal for Sync, or exact SHA and publication for revision
Verify. Broad requests continue to use ordinary serial execution.

The peer retains its shared worker companion through its Started acknowledgement,
read-only target inspection and drain acknowledgement. It rechecks control,
the original custodian and its native view before accepting physical evidence.
Receipt of a preparation grant confers no archive mutation, hashing, publication
or result-delivery right. Physical inspection cannot run the ordinary Sync or
Verify command under the controller's observed flock. The selected owner
keeps the reservation until it proves the original process and descendants
stopped and reconciles the affected state. The two existing private claim
formats keep their original lease and report bytes.

If that controller dies with a preparation outstanding, its replacement
keeps admission held. The original attempt, grant and acknowledged frames
remain in SQLite. Follow the [stopped-target recovery procedure](recovery.md#recover-a-job-with-a-frozen-storage-target).

The private scoped pull returns `repository_busy` when the first queued
preparation for that role is waiting for an active attempt on the same
target and repository. Changing the requested branch or SHA leaves the hold
in place. The authenticated legacy pull retains its existing `busy` reply.

### Scoped transfer and verification admission

Private protocol version 4 first offers one read-only planning ticket to the
registered worker. The ticket identifies the frozen job, original worker,
target and revision of the capacity ledger. It carries no execution lease.
Planning and admitted attempts share the workflow limit. If a planner
exits before admission, its original pidfd lets the scheduler offer that
place again. Draining invalidates pending tickets. Their places remain charged
until the original worker returns its completed plan or declines the ticket,
or its pidfd confirms exit. A protected change of mode waits for these planners.
During listing, a worker sends the original request and the ID of the ticket
it holds. The controller returns the same frozen ticket after checking both
the ID and the original request. A cancelled job or
revoked ticket closes the bounded listing and the worker acknowledges its return.
If the companion lock, original trust or read-only plan is unavailable, the
worker releases its planning guards and declines that exact ticket. If guard
release or delivery of the decline is uncertain, that slot exits. The selected
writer can reclaim an outstanding seat once the original pidfd confirms exit.
Releasing a physical reservation requires the separate producer termination
and reconciliation checks.
The worker resolves the immutable source or publication and measures the
target filesystem before asking the selected writer for an attempt. Admission
checks that the ticket, plan and target still match. An exclusive native
provider validation must have completed successfully for the frozen target,
physical filesystem, provider policy and publication mode during this boot
and authority selection. The most recent target observation must still name
that operation. Hardlink publication requires a positive hardlink probe.
Workers recheck the mount, identity and free space passively during scoped
work. Run a fresh provider Validate under the maintenance barrier if the
matching evidence is missing. One SQL transaction
then assigns the repository, workflow, file-transfer and hash slots and the
remaining physical byte reservation. The worker can start the admitted
phase only after authenticating the original custodian and receiving its
kernel exclusion for that attempt.

Scheduling rotates among eligible targets and repositories. Each bounded
selection page excludes jobs already offered to a live planner. A job waiting
for free space leaves unrelated candidates eligible on the next visit.
If a peer changes the shared ledger between a physical sample and its SQL
update, the worker samples the same pinned filesystem again. A superseded
allocation, genuine space refusal or uncertain commit stops new work. An unknown shared
quota is charged against every possibly related reservation. The owner
rechecks space at each physical allocation and before publication. A failed
check stops further allocation and keeps private state with its attempt
until its producers have stopped and its effects have been reconciled.
A lost claim or lock-delivery reply stays with the original attempt through
fencing and reconciliation. Private version 3 retains its preparation-only grant.
An idle slot exits when dispatch reports a drain. It makes no further claims.
The protected [aggregate limits](configuration.md#database-authority-boundary)
apply across all active attempts, including attempts awaiting reconciliation.

### Native target job workers

Select the database job profile with running execution and the
[native storage execution setting](configuration.md#storage-resource-profile).
Each role uses the ordinary dedicated worker entry point,
`python -m hfcache.job_worker_bootstrap`. Keep its existing `--config`,
`--role`, `--controller-socket`, `--companion-lock`, `--instance-lock`,
`--lock-directory` and expected controller UID. Add `--storage-policy` with
the same protected file selected by the API.

Realize the approved targets through the enrolled provider. The original
archive and managed mountpoints must be visible on the host and in each
worker's separate private mount namespace. Mark the worker's mount tree
recursively private before domain work. Keep the enrolled unprivileged
service UID/GID, initial host PID namespace, original archive-lock inode,
`NoNewPrivileges=yes` and empty effective, permitted, inheritable and ambient
capability sets. The worker needs read access to the host mount table at
`/proc/1/mountinfo` and the NFS volume table at `/proc/1/net/nfsfs/volumes`.
A confined native worker or recovery observer that cannot open the volume table
for reading may use a system-manager read-only bind of that kernel file at
`/etc/hfcache/storage-provider/kernel/nfs-volumes`. The process verifies the
exact procfs root, device, read-only mount options and descriptor mount ID
before and after reading. The source inode must agree whenever visible.
Retain role-specific sockets and filesystem permissions. The verifier
remains offline and receives no Hub credential.

Start the worker and recovery observer after the provider has mounted the
approved targets. In the native systemd profile, keep `ProtectSystem=strict`
and omit the original archive's parent and the managed mount base from
`ReadWritePaths=`. A recursive bind of either parent can duplicate an NFS
leaf in the role's mount table. During installed qualification, open each
target directory without following symlinks. Its descriptor's `mnt_id` in
`/proc/self/fdinfo` must identify the single NFS leaf at that exact path in
`/proc/self/mountinfo`. Compare both the host and role views against the
enrolled source, export root and NFS options. On the qualified native host,
both leaves retained `rw,nosuid,nodev,noexec` without a parent write
exception. Keep filesystem permissions specific to the role, including
read-only archive access for the recovery observer.

Run the publishing writer and the offline Verify executor with the enrolled
service user and group, `DynamicUser=no`, `UMask=0027` and an effective
`RestrictSUIDSGID=no`. Sync creates its staging tree at mode `02750` and
applies that mode before renaming it into the publication. Verify writes a
run report and the consumer-visible verification catalog, whose parent uses
the same directory mode. The umask preserves group read access on new cache
blobs that become hardlinked payloads. Dynamic user allocation forces
`RestrictSUIDSGID=yes` even with an explicit override. Preserve
`RemoveIPC=yes`, private temporary directories, the role-specific credential
masks and the verifier's offline controls. The read-only recovery observer
can retain its tighter mode restrictions. See [decision 61](adr/decision-061.md)
and [decision 66](adr/decision-066.md).

The root-owned confinement receipt pins the unit fragments by digest.
To change a fragment, drain the original cohort, preserve its receipt and
repeat cold qualification of the replacement units before starting the
controller with the new enrollment. Include the actual mount checks in
the post-realization qualification.

#### Render the optional CentOS service fragments

Use the release's [native job unit renderer](../scripts/render-native-job-unit.py)
with the Python environment of the reviewed versioned native release. It reads
two local copies of configuration and writes one unit to standard output.
Stage this immutable native release before the initial database selection,
or use an independently approved version already present. The stock native
installer enforces legacy authority even for `--no-switch`. Use
the capsule SHA-256 from the independently approved installed issuer artifact,
the exact server TOML for `/etc/hfcache/server.toml`, and the JSON policy from
its `storage_targets.policy_file`. The TOML contains references to credentials.
The renderer reads only the TOML and policy. Supply the actual nondelegated
worker slice from the protected confinement qualification.

```bash
renderer="$RELEASE/scripts/render-native-job-unit.py"
python="$RELEASE/.venv/bin/python"
site=("$CAPSULE_SHA256" --server-copy "$SERVER_COPY" --policy-copy "$POLICY_COPY")
"$python" -IB "$renderer" writer "${site[@]}" --cohort-slice "$WORKER_SLICE" > hfcache-job-writer.service
"$python" -IB "$renderer" verifier "${site[@]}" --cohort-slice "$WORKER_SLICE" > hfcache-job-verifier.service
"$python" -IB "$renderer" observer "${site[@]}" --observer-guard "$RELEASE/scripts/restrict-native-observer-ioctl.py" > hfcache-job-recovery@.service
systemd-analyze verify hfcache-job-writer.service hfcache-job-verifier.service 'hfcache-job-recovery@.service'
```

For a scoped fixture, add `--effect-launcher "$RELEASE/scripts/launch-native-effect-cohort.py" --effect-slots 1`
to the writer and verifier render commands. Qualify a single slot first.
Increase the slot count only within the qualified workflow and phase budgets
after drain, conflict exclusion and stale-owner recovery have been demonstrated.
For a replenished publication writer, render its stable supervisor and each
numbered worker separately. Qualify those fragments and the independent observer
before commissioning the initial workers. See [commissioning a disposable native
effect cohort](archive-ownership.md#commissioning-a-disposable-native-effect-cohort).

Use the canonical `hfcache:hfcache` account with the enrolled service UID/GID,
and both `authority.jobs` UIDs equal to the API UID. The writer and verifier use
their own configured socket and existing 0600 instance lock, the common
companion lock and the original `/run/hfcache/hfcache.lock`. Their Landlock
rules allow ordinary-file operations in the private temporary directory and
the two approved archive locations. The protected managed base must be
dedicated to the provider. On this CentOS profile, original storage is
`/srv/hfcache`, the validated read index is `/var/lib/hfcache/read-index`
and the loader uses `/usr/lib64`. Review the effective systemd unit and
filesystem layout against the actual protected enrollment.

For credentialed Sync, pass `--hub-credential /etc/credstore.encrypted/hf-token`
to the writer invocation with its independently provisioned encrypted source.
The unit name in the example determines the delivered credential path. Keep
the controller's existing distinct-secret comparison and the site's Hub
endpoint, DNS, CA and egress policy. The verifier and observer run in private
networks with AF_UNIX only. The observer combines read-only Landlock rules
with syscall restrictions on ownership, permissions, timestamps, extended
attributes and asynchronous I/O. The versioned observer launcher uses
CentOS x86-64 host Python at `/usr/bin/python3.12` and the distribution
`/usr/lib64/libseccomp.so.2` to admit FIONBIO for CPython socket
deadlines and FIOCLEX for close-on-exec during file and module startup.
Other ioctl requests are denied. Pin the launcher
alongside the fragment and independently verify its root-controlled local
ancestry, interpreter, library, and Landlock-enabled `/usr/bin/setpriv`. Verify these effective restrictions
on the selected kernel and manager while the NFS leaf retains its approved
mount options. The observer reads the per-attempt grant that
the enroller creates beside `/etc/hfcache/authority.json` after startup.
Review the entire `/etc/hfcache` subtree. Put each site-specific protected
credential or state directory and unrelated private socket in a repeated
`--mask /absolute/path` for every role that must be denied access. Use
existing directory masks for locations where new protected files may appear.
The renderer derives masks for the configured SQL, operation state,
credential files, qualification, API lock and other role's endpoint.
Confirm effective same-UID denial under the site's SELinux labels, including
peer descriptors and credential stores. The only credential delivered to
the writer is its explicitly configured Hub token.

For cold qualification, retain the exact final fragment paths and hashes in
the existing root-owned confinement receipt with the real cohort, boot,
worker UIDs and original interlocks. The qualified worker slice excludes
the API and the independent observer. Review the controller's selected
[provider activation and boot projection](deployment-centos-stream-10.md#optional-native-storage-provider).
Before allowing claims, verify each role under its effective confinement,
including absent SQL and credentials, the real locks, the NFS descriptor
checks above, writable publication/report modes and offline network denial.
Start the reviewed role units explicitly after realization. Exercise target
Sync and Verify and an independent read-only consumer. For stopped recovery,
start the per-attempt observer and use the [stopped-attempt enrollment
procedure](recovery.md#recover-a-job-with-a-frozen-storage-target). Join the workers before normal
provider withdrawal. The distinct existing verification service and socket
continue to serve the legacy verification protocol.

The named disposable native profile exercises a separately enrolled API,
broker and test archives. Rendering and `systemd-analyze verify` check the fragment and syntax offline.
Canonical deployment requires its own release, service account, socket labels,
storage and cold qualification, including observed live isolation and grants.

An authenticated claim from a matching live role makes that role available
for admission. The storage profile's `target_aware_execution_available`
summarizes support for all three commands. Each admission checks the role
it needs. Before an effect the worker takes the original global lock and
rechecks its actual mount, sentinel, the enrolled policy and the physical
identities of other targets. Provider drain and disable continue to account
for accepted work. A missing target cannot redirect a job to the original.
When the deployment selects a newer storage policy, existing jobs and retries
still use the version and mount base frozen at admission. Keep that version
approved in the native enrollment while its targets are in use. A worker
cannot claim a job whose frozen policy has lost approval.

A queued job waits while the native broker closes the previous storage
operation. The provider's result can already be visible in SQLite while the
broker still holds the original archive lock. The controller dispatches the
next job after the registered broker confirms closure. Contention from another
archive command still uses the job's frozen lock-wait setting.

### Understand a job that is not advancing

Open the server Jobs list in a fresh authenticated session and use the existing
job ID. Closing a tab or losing local storage does not remove accepted work.
Check the current state and last recorded phase before submitting a new Sync.
Queued means accepted intent; it does not mean transfer has begun. Saving a later
Library edit cannot change that job's frozen versions or resolved SHA.

A healthy API may have a paused, unavailable or busy executor. Operators should
check executor availability and drain state separately from API readiness. A
lost heartbeat or connection leaves the original owner in place; do not clear
its hold or start another writer. After reconnect, observe the same job rather
than repeat its action. A retained revision can reconcile without a transfer;
an unknown total remains unknown.

Needs attention means the server lacks sufficient safe outcome evidence. Preserve
the original job, run and transaction identities and use [archive recovery](recovery.md)
for publication evidence. Known process stop alone cannot establish whether a
publication happened. Legacy receipt/helper uncertainty still follows
[original-job recovery](job-recovery.md). Database authority remains unavailable
for deployment until the cutover and installed qualification are complete.

If the database is full, locked, backpressured or otherwise unavailable, keep the
existing job and original action key. A failed or missing response does not prove
the action was never admitted. After service access returns, use the existing
job page or the original key lookup; do not create a new Sync to recover the
response. Only the committed job or action can resolve a lost acknowledgement;
missing history must not make it a new action. A refused pre-commit write must
leave its earlier accepted state intact.

Internal worker-report retries are finite. A server outage can outlast that budget,
so the worker may exit without receiving its last acknowledgement. Its exit does
not erase accepted intent or prove whether a publication happened. Read the stored
job and keep any uncertain scope held until actual stopped-owner and effect
reconciliation establish a safe next step. Preserve open publication journals and
their staging when cancellation or lost target custody interrupts preparation.
[Recovery evidence](recovery.md#transaction-refusals).

For an uncertain Save, keep the unsaved text and read the current resource again.
Compare its version and value before deliberately replacing or discarding the
draft. Saving current configuration cannot repair or retarget an older job's
frozen execution. A restored authority with missing newer history stays held;
unavailable state is not an empty queue or proof that an old key is unused.

Operators should preserve the database, WAL/sidecars, owner lineage and original
worker/publication evidence before repair. Releasing a lock, restarting an API or
relieving disk pressure does not establish that an earlier worker stopped. Follow
the [database preservation runbook](database-operations.md#preserve-admitted-jobs-and-bindings)
and [fenced authority recovery](database-authority.md); do not replace an owned
database with a derived read index or delete bindings to clear a failure.

### Recovery, cancellation and retry

Recovery keeps the original job and frozen configuration. A replacement attempt
requires controller-validated stop or effective fencing of the original owner,
followed by exact artifact reconciliation. A heartbeat timeout, missing PID,
released lock or stopped browser cannot supply that proof. Lost original process
handles after restart remain an explicit hold unless separately qualified fencing
evidence covers the original owner and descendants. Source process/session checks
do not establish installed confinement or exclude escaped descendants.

Before publication, compare the prepared target/archive, SHA, publication ID,
generation, manifest digest, transaction, exact paths and expected old reference.
After publication, adopt only those exact durable artifacts and validated journal
facts. Complete justified filesystem/catalog bookkeeping through the existing
locked recovery engine, then finalize SQL evidence. Neither adoption nor a new
current reference invents content verification, retention completion, a run report
or an original domain Envelope. Conflicting or incomplete facts remain scoped
Needs attention, preserving the original files and evidence.

Automatic attempts are bounded to three total attempts per job and cover only
explicitly classified idempotent failures or reconciled interrupted steps. Preserve
the original configuration, policy and every once-resolved SHA. Freeze each
attempt's ordered unfinished-item selection before dispatch; an empty selection
never means all repositories. Completed siblings are not rerun. The complete
operational configuration and fingerprint remain frozen while actual execution
uses that approved selection. Old checkpoints cannot authorize a different attempt.

Retry failed items creates a linked new job from exact historical versions and
resolved SHAs. The request cannot replace selectors, revisions or policy; later
Library edits cannot retarget it. Unresolved, uncertain, protected external or
unreconciled effects do not become retryable merely because they are old. A new
Sync is the separate intention that may resolve a newer upstream head.

Queued cancellation commits atomically against claim. Running cancellation first
records Cancel requested. The worker honors only an approved cooperative boundary
after joining producers; uninterruptible transfer and critical publication remain
requested until termination and effects are proven safe. A completed publication
can legitimately win that race. Cancellation never rolls back published content
or infers that a protected host/helper effect did not happen.

The original-result resource retains its exact whole-job domain proof. A partial
attempt's original result remains scoped to that attempt. A separate typed outcome
resource presents the aggregate item evidence, attempt scopes and original-result
availability (whole job, partial only, not produced, or expired). It reads job
and item state with the corresponding evidence in one database snapshot, so a
worker commit cannot combine earlier item states with later evidence. Cancellation
before execution can have no original result. Reconciled aggregate completion
records its own evidence and time, without inventing a domain exit, run timestamp
or result digest. Ordinary original outcomes preserve their existing identities.
Here, not produced means no original result was committed in the job authority;
it does not prove nonexecution or that a worker never held an unreceived result.
The aggregate also exposes a linked retry's original source job ID, independently
of the unchanged frozen-intent format.

Safe cancellation may preserve known staging, download cache and journals for
ordinary later recovery. It neither shortens their age policy nor rewrites them
as cleaned. New work still follows the existing locked preflight/reconciliation
rules, including their allowed waits for fresh known staging. Unknown or critical
publication evidence retains its hold.

### Database schedule intent

Application schedules are desired product state, separate from protected host
timer controls. Each immutable revision retains its real authorizing principal;
the scheduler cannot fabricate a bearer subject. Fresh authorization and a
separate protected deployment qualification gate precede firing/execution. Desired
state, import, restore and controller resume cannot open that default-closed gate.
Imported native calendars retain raw provenance and remain disabled until a
separately authorized transition proves the old schedulers and observers drained.

Supported calendar intent is daily or weekly at canonical minute-precision HH:MM
in an explicit available IANA time zone. Weekly days are ordered unique ISO1–7;
daily intent has none. Nonexistent DST times are skipped; ambiguous times choose
the first UTC occurrence. Misfire policy is skip or latest: skip accepts only the
fixed 60-second lateness window, while latest admits at most one latest nominal
firing and records the covered interval without inventing a missed-run count.
Creation, edits and resume anchor future-only, so paused/imported history does not
catch up. A persisted UTC consumed-through cursor never moves backward.

A firing's nominal UTC identity, schedule revision, principal-bound job admission
and due-to-job link commit together. Exact queued coalescing may share a job only
when its full frozen intent agrees. Restart cannot duplicate a consumed firing.
Candidate calculation examines at most32 local dates; an unprovable candidate is
an explicit hold. The runner admits no unbounded backlog and cannot become a
second systemd scheduler. Its finite row, turn and permanent-identity budgets
refuse new work instead of deleting unknown or consumed firing evidence.

## Authority selection and preservation

Migration drains old admissions, executors, installers, timers and observers;
freezes legacy writers; backs up; imports into an unselected generation; verifies
identities, counts, digests and constraints; and commits explicit selection.
Imported schedules remain disabled until a separately authorized operator
transition. Missing selected authoritative state fails closed. A derived-index
rebuild must never replace authoritative state. Keep legacy source bytes and
provenance, exact terminal results and unknown outcomes independently of runnable
jobs. Advanced legacy history retains receipt/run/helper identities and the
[original recovery requirements](job-recovery.md). After selection, those stores
are read-only historical sources. Observe original admissions and closed
dispositions first; reject fresh Basic and bearer legacy commands before helper
authorization or permanent-refusal bookkeeping. Exact duplicates and conflicting
original bindings retain their existing observation and conflict semantics.

Database-aware backups include intent, bindings, history and recovery metadata.
Restore starts execution-paused under a new execution identity, preserving claim
high-water and protected bootstrap. Prove previous
publishers stopped/fenced and reconcile artifact evidence before resuming. Test
both DB older than artifacts and artifacts older than DB; mismatches cannot become
automatic replay. Downgrade requires frozen admissions, preserved stores, compatible
export and reviewed outstanding-effect reconciliation. Merely starting an old
binary or restoring old TOML is prohibited. Follow the
[authority runbook](database-authority.md); the separate
[derived-index procedures](database-operations.md) cannot recover owned intent.
