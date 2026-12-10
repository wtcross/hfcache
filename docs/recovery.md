# Recovering hfcache

Start with execution state, then archive evidence. Preserve original operation
handles before changing services or storage. Recovery needs the applicable
operator authority; it does not grant permission to change guards, mounts,
credentials or schedules.

For selected database authority, begin with [Reconcile a database-owned job](#reconcile-a-database-owned-job).
Use the [fenced authority restore procedure](database-authority.md#restore-safely)
for owned SQL state. The original-operation commands in the next section inspect
retained legacy history.

## Establish execution state

Use the [profile-specific API client](operations.md#choose-the-client-and-authority),
with a protected REST credential. Commands below use that guide's `HF` shell array.
A reader can observe and preview; actual recovery/repair/verification needs a writer.
All archive reads require the appropriate live-storage prerequisites and acceptance.

For a lost acknowledgement, observe first. Before filesystem maintenance, restore,
upgrade or rollback, establish the required quiescence:

1. Preserve the original key, operation ID, exact result/error and known domain
   run/transaction IDs. Look up the original key in its credential-class namespace.
2. Inspect exact operation status/events/result under a finite deadline. HTTP 202
   is admission and result HTTP 200 can contain a failed domain outcome.
3. If outcome/liveness is uncertain, preserve all evidence. A missing/expired or
   interrupted receipt does not prove nonexecution; never repeat with a new key.
4. When filesystem quiescence is required, stop fresh API admission and drain
   accepted work while the verifier remains
   available for exact outcome handoff. Then drain the verifier. Follow
   [server restart/drain](server.md#restart-and-drain) and the selected deployment
   lifecycle; client exit, free flock, old running label, PID or wrapper exit is
   insufficient proof that execution ended.

Normal lookup/observation or an explicit identical-key retry does not require
taking services down. After approved quiescence/restore, deliberately restart or
reopen compatible API/verifier services with reconciled history before submitting
new maintenance/verification jobs; a drained runner rejects new work. Reopening
services never lifts the selected read-only guard or supplies workload approval.

Reader-capable observation creates no operation and changes no archive evidence:

```bash
"${HF[@]}" operations lookup -- 'original-key'
"${HF[@]}" operations show -- '0123456789abcdef0123456789abcdef'
"${HF[@]}" --wait-timeout 300 operations wait --after 12 -- '0123456789abcdef0123456789abcdef'
```

Use saved handles rather than synthetic examples. `HFAPI020` preserves uncertain
POST acknowledgement; `HFAPI019` stops connectivity/observation; `HFAPI018`
rejects protocol/identity. None grants cancellation, replay or recovery authority.
Quiet output still retains handles, warnings/errors and explicit event gaps.

<a id="preserve-four-kinds-of-authority"></a>

## Preserve archive and control authority

| Evidence | Authority and preservation |
| --- | --- |
| Archive manifests/references/journals/reports/audit | Immutable content expectations, exact publication and transactional checkpoints; authoritative archive evidence |
| API receipt/event/result store | Durable key/route/body-digest/class binding before 202, admitted policy and exact terminal result; service-private, not exported |
| Private verifier receipt/result store | Exact surviving worker execution/outcome and result digest; distinct from the API store |
| Scheduled pending handles | Durable original key before the sole POST; existing handle permits lookup/observation only |
| Selected owned database | Saved Library versions/tombstones/audits, immutable jobs, permanent principal-scoped bindings, attempts/events/results, disabled imported calendars, import provenance and restore/recovery decisions; preserve the complete database-aware image and original owner-lock lineage |
| Protected external selection and transition proposals | Root-owned authority identity/barrier and exact root/service handoffs, separate from restored SQL; retain original bytes and verify fresh qualification before finishing a transition |
| Native archive handover | Preserve the original root-owned approvals, the service's durable pending and completed receipts, and the selected execution mode and hold in SQL. Record the original controller birth, provider registration, qualification, interlock identities and every outstanding worker. |

Preserve every applicable family across restart, credential rotation, backup and rollback. API
state defaults to `/var/lib/hfcache/api`; selected profile paths are explicit in
[server](server.md) and [containers](containers.md). API/verifier stores contain no raw key or credential; scheduled handles
intentionally retain the original nonsecret key. None is replaceable by an
archive snapshot. Never merge stores,
hand-edit states, clear uncertain history or unlink any instance/store/archive lock.
Only validated terminal succeeded/failed API history may expire under configured
retention (30 days by default). Durable job bindings and retained summaries follow
their separate permanent-history contract. Count/space exhaustion refuses new admission,
rather than shortening the window or deleting uncertain evidence.

If a native mode switch loses its reply, use the recorded ID and exact
approval digest with the original issuer. Read its current mode separately
from any completed historical receipt. If the switch remains pending,
preserve the original archive and target locks and reconcile the actual
worker cohort before any conflicting work. A newer process cannot finish
an older process's approved operation by reusing its ID. Check the selected
handover hold and its delivery digest even when no file was published or
the selected mode is already global. Any outstanding digest keeps claims
closed. Preserve both original directory inodes and the root approval.
A matching, durable completed return can be recognized under the protected
startup fence for the same execution, qualification and archive. Missing
terminal evidence, a substituted directory, an abandoned scoped owner or
a different execution requires separate reconciliation. Follow the
[native handover procedure](operations.md#hand-over-a-native-archive-controller).

On legacy API restart, ordinary queued/running work is not requeued. Exact matching live
verifier state is reattached; exact matching terminal evidence closes the parent
receipt without rerunning. Unavailable, unsafe or mismatched status preserves the
active receipt and closes execution admission across restarts. Trusted missing/
interrupted worker evidence permits parent interruption. A restarted worker cannot
be its previous live instance and marks unresolved private receipts interrupted.
Healthy exact-ID/metadata observation remains available for diagnosis. No crash
protocol promises automatic exactly-once execution after history loss.

## Reconcile a database-owned job

The preceding receipt non-resumption rules apply to the legacy authority. The
separate SQL controller can safely resume only supported frozen steps after the
proofs below; importing an old receipt never makes it executable. Discover the
job through `jobs list`, then read `jobs progress`, `jobs history` and `jobs
outcome` using the same protected client. Keep the job, attempt, original domain
run and transaction IDs distinct. Reconnecting and watching use GETs only.

1. Preserve the admitted Library versions, resolved SHAs, original results and
   journals. A fresh current configuration or moving branch cannot replace them.
2. Reattach an exact still-live worker or adopt its authenticated joined outcome.
   Missing heartbeat, lost socket, timeout and a free lock do not prove it stopped.
3. For process-loss recovery, require current kernel stop identity and qualified
   descendant fencing. The source constructor defaults to denial. A prior stored
   qualification does not survive as permission after a restart or restore.
4. Under global archive exclusion, reconcile exact target/publication/manifest/
   reference and complete report/journal evidence. Completed effects can close
   SQL bookkeeping; a known safe unfinished subset can use a bounded new attempt.
   Publication-only, corrupt, unknown or protected-effect ambiguity remains held.

At most three attempts are sealed per job. Automatic retries keep the same
immutable intent and already resolved pins. `jobs retry-failed` is a separate
writer action for eligible original failed items; it creates a linked child and
preserves the parent's result and successful siblings. To observe a lost action
reply use its original `retry-lookup` or `cancellation-lookup` key. Never submit a
new latest-head Sync to recover an existing job.

`jobs cancel` cancels queued work atomically. Running work remains cancellation
requested until safe boundaries and actual stopped-operation proof. If publication
already committed, its original success can win. A proven safe stopped retry can
be cancelled without launching another worker; unknown effects stay Needs attention.
Cancellation never authorizes deletion, journal cleanup or grace-period bypass.
Staging/cache/journal retention can remain after a safely cancelled job; the job
state makes no clean-archive claim. Existing recovery ages and quarantine rules
still govern separate archive cleanup.

An aggregate read is not an original executed Envelope. `/result` is available only
for an exact whole-job original; a partial original is scoped to its attempt.
Queued cancellation and reconciled artifact outcomes can have none. Read compact
provenance instead of inventing a domain exit. See [job recovery](jobs.md#execution-and-recovery-boundary)
and [advanced event observation](jobs.md#advanced-event-observation).

## Inspect before changing archive state

These reader metadata commands use authenticated HTTP without Hub contact,
payload hashing, archive lock or receipts:

```bash
"${HF[@]}" status
"${HF[@]}" list --revisions
"${HF[@]}" verify --estimate
```

Status may succeed while reporting degradation, unknown confidence, quarantined
bytes, unfinished transactions or unexplained entries. Use `runs list` to obtain
a domain run ID and `runs show` to read that exact report, as shown in
[operations](operations.md#read-status-and-inventory). Operation and request IDs
cannot substitute for domain run IDs. Inspect exact publication and original
report identity independently of the current query fingerprint.

Recovery preview is a reader-capable keyed job. It reads metadata and persists
receipt/event/result history, although it changes no archive state:

```bash
"${HF[@]}" recover --dry-run
```

It is subject to deployment/storage restrictions and does not establish executor
termination. Review `actionable`, `blocked` and each remedy. Apply is a separate
writer request, derives fresh evidence under the common lock and never trusts a
posted preview. Both recovery HTTP bodies are exactly `{}`. Never initialize an
existing archive; missing sentinel/health/recovery does not authorize initialization.

## Integrity failure and repair

Actual verification is an offline writer job in the private no-IP/no-credential
worker: locked preflight, payload hashing, report/catalog and receipt persistence.
It does not repair, prune or change expected digests. Full verification finding
exit 40 is different from a successful status query reporting degradation.

A stopped native revision Verify is recoverable only when the original receipt,
the exact run report and the matching catalog entry agree. Recovery adopts that
completed evidence and derives terminal success or failure from the report exit
code. Missing or contradictory report/catalog evidence is an explicit hold; it
does not retry a verification whose effect was already completed or synthesize a
report from the stopped process.

```bash
"${HF[@]}" verify --full
```

Preserve findings with repository, full SHA, publication ID, path, expected and
observed size/digest. The immutable manifest's expectation never changes to match
damaged bytes. If upstream still serves the immutable revision, use explicit repair;
otherwise consider an authorized snapshot restore. If neither source exists,
preserve the manifest/audit and stop rather than inventing content.

The [browser repair workflow](web-ui/maintenance.md#repair-from-an-integrity-finding)
starts from an exact report finding and rechecks its SHA reference and manifest.
That fresh observation is not publication compare-and-swap authority: the existing
repair request names a SHA, and the result's actual retired and replacement
publication IDs remain authoritative for what executed.

```bash
"${HF[@]}" repair model:organization/model@0123456789abcdef0123456789abcdef01234567 --reason 'digest mismatch investigation'
```

Repair requires writer capability, installed Hub authority, common lock and NAS
write acceptance. It creates receipt/history, isolated repair cache, replacement,
audit and reports. The sequence preserves original findings and damaged instance,
downloads only that immutable SHA into `.store/repair/<txn>/hub`, verifies every
path/size/SHA-256 against the original manifest, and re-reads the new immutable
publication before switching references. It uses a new publication ID but retains
publication generation and original expectations. Per-SHA reference switches first;
current switches only when it names the replaced instance. The retirement record
captures the reason and old identity. The implicated canonical cache revision is removed.

An interrupted repair resumes the original journal. Recovery checks the
original manifest digest and the exact previous and replacement references
before moving either pointer. A conflicting reference, missing original
retirement policy or unverified replacement leaves the affected artifacts
available for inspection.

Upstream mismatch refuses `HFRET006`/50 without replacing the published instance;
it can still leave isolated cache/transaction/control evidence. Do not describe
that refusal as proof of no writes. Successful earlier independent work also
survives later failure. After repair, full verification must establish clean bytes.

### Grace and quarantine

The retired locator remains readable for `repair.retired_instance_grace_hours` (at least seven days; seven days
by default), allowing pinned consumers to finish. Grace is finite; consumers fail
closed/retry a fresh current resolution if an exact locator disappears.
Grace starts after the final reference switch decision. Cleanup rechecks the
recorded deadline, both references and both artifact locations when it acts.
After grace, `recover --apply` moves the retired tree into quarantine, preserves
the original manifest byte-for-byte in repair audit and completes retirement
cleanup. It does not delete the retired tree or empty quarantine automatically.

Supported quarantine cleanup applies only to explicitly named abandoned publication
staging already rolled back by recovery. Review the IDs supplied by status:

```bash
"${HF[@]}" quarantine --dry-run 0123456789abcdef0123456789abcdef
"${HF[@]}" quarantine --apply 0123456789abcdef0123456789abcdef
```

Preview is a reader-capable receipt-producing job; apply is a separately keyed
writer/locked archive mutation. Complete batch proof precedes any removal: each
entry must be empty or redundant against freshly verified matching files in the repository's current retained
publication, with matching current/per-SHA references and manifest.
Repair quarantine, unique/unexplained bytes, unknown identities and unfinished
work refuse. Journals survive and interrupted cleanup can resume through the same
proof. No unrelated recovery or arbitrary path deletion is authorized. Quarantined
logical bytes are not uniquely reclaimable NAS space.

## Transaction refusals

Recovery prefers over-retention and stops at exit 20 when it cannot prove one
resolution. Preserve original journals, timestamps, trees and audit; do not move
journals aside, rewrite checkpoints or manually quarantine a tree to unblock work.

| Code | Evidence problem | Next step |
| --- | --- | --- |
| HFTXN001 | Unsupported/malformed journal | Use a compatible reader or authorized restore; preserve original bytes, never edit them to parse |
| HFTXN002 | Impossible checkpoint order | Establish provenance and actual filesystem state against the checkpoint contract |
| HFTXN003 | Journal/filesystem contradiction or malformed retirement evidence | Diagnose restore/deletion history; preserve named evidence and restore only through a reviewed procedure |
| HFTXN004 | Ambiguity or needs_operator state | Resolve the underlying condition with explicit evidence; never guess or discard the blocking record |

Read-only metadata and recovery previews remain diagnostic paths subject to their
own bounds and safe-read refusals. Actual verification can diagnose readable
retained data but is still a writer/locked/report-producing workload, not a
universal bypass for broken mounts or unsafe policy.

Prune and whole-repository purge share `prune_logically_committed`. Before it,
`rollback_prune` restores all manifests/trees and refs last. At/after it,
`complete_prune` finishes byte-identical manifest audit, per-revision purge reasons
and owned trash cleanup without republishing. A purge is one transaction per
repository; previous committed repositories may remain removed after a later
failure. Keep journals when choosing a rollback binary.

For a single-revision prune, a conflicting current or per-SHA reference,
both copies of a tombstoned tree, a changed manifest or an unexplained trash
entry requires inspection. Preserve both locations and the original journal.
Apply rechecks the commit point and physical evidence. A prune or purge that
crossed its commit point after a preview requires a fresh recovery plan.
After commit, an existing audit record must describe the selected revision,
and the archived manifest must match any remaining tombstoned copy.

Before selecting a rollback binary, use the [selected database artifact
compatibility table](deployment-centos-stream-10.md#selected-database-artifact-compatibility).
Stop while an open, unfinished or conflicting prune/purge journal exists; an
older reader may restore stale current state. Reconcile with the writing release,
retain the original journal and recheck the physical evidence first.

For a publication that reached the tree rename, inspect the per-SHA reference
and current reference together. The journal records their previous byte
digests and the intended publication. Recovery completes a matching switch
even when the SHA has an older generation. A conflicting value yields
`HFTXN003`. Preserve both reference files, the journal and the manifest for
the affected repository.

An interrupted download retains reusable cache but may leave publication staging.
Find the exact publication transaction by its run, repository and resolved SHA.
Retain its journal and staging if cancellation, target identity changes or an
unacknowledged checkpoint interrupts preparation. A drain acknowledgement
records the joined command boundary. Establish actual original-owner stop and
effect reconciliation before releasing an uncertain durable job's slot.
Ordinary recovery honors `sync.stale_staging_age_hours`. The narrow supervised
zero-age exception requires exact stopped-run identity, proven executor exit,
common lock, no other unfinished work, and an empty `staging_created`-only
publication. There is no public CLI/API threshold override; posting `{}` does not
select this exception. It requires a separately reviewed procedure and grants no
general cancellation, replay or permission to edit timestamps/configuration.

## Restore from a snapshot or replica

NAS restore is separate operator work, after exact execution quiescence and an
authorized restore decision. Record damaged identities/findings, resolve or
explicitly account for open transactions, and select evidence from after the
publication but before damage. Prefer the narrowest proven scope: individual
files, one publication instance, one repository, then the whole dataset only when
necessary. Never copy directly into a publication as an ad hoc repair procedure.
Any reviewed restore must preserve original expectations and account for shared
hardlink/cache inodes, refs, journals and audit together.

Do not restore `.store/` selectively: journals, staging and cache must remain
consistent with publication state. An archive rollback does not roll back local
API/verifier stores, pending handles or the selected owned database and external
barrier. Preserve/reconcile those independently using the
[authority restore procedure](database-authority.md#restore-safely);
missing history remains uncertainty. After an accepted restore, full verification
must reach clean/0 and recovery preview must show actionable 0/blocked 0. A failed
verification means the source snapshot or restore scope is wrong; expectations
never change to make it pass.
Clean archive verification alone cannot release an owned database restore hold or
prove that missing newer keys, jobs or Library history never existed.

## Lost host and damaged derived metadata

Losing the writer can lose authoritative local control history even when NAS data
survives. Recover protected settings, API/verifier stores, scheduled handles,
owned SQL state, original owner-lock lineage, external selection/proposals and
credential delivery through an authorized replacement-host procedure; do not treat
all `/var/lib/hfcache` data as rebuildable. Preserve the existing archive UUID and
export identity, never initialize it again. Mount/sentinel/credential/read-only
acceptance must precede any workload.
The initial owned restore supports the same original device/inode lineage only.
A lost host/lock needs a separately designed authority-transfer procedure; creating
a replacement lock or copying the marker cannot authorize a new controller.

Catalogs are derived convenience data; metadata readers use authoritative
manifests/references and report unknown confidence for unsafe/missing verification
catalogs. Do not delete a catalog to demonstrate reconstruction or trigger a write
on a guarded installation. Normal separately authorized writer activity maintains
its derived output; MCP/metadata reads never rebuild it.

A damaged `current.json` is an integrity finding (`HFVER008`); unreadable identity
has null SHA/publication in the report rather than invented attribution. It stays
outstanding until full verification re-reads it. Consumers fail closed. Highest
retained generation alone cannot reconstruct intended current: a valid sync can
return to an older retained SHA. Use unambiguous original references/checkpoints
and intended-current evidence; never infer from mtimes or copy a guessed reference.
If that evidence is unavailable, preserve everything and seek an authorized restore.

## Retire a disposable provider installation

For an enrolled first realization whose validator could not start, leave the
original controller and broker running and observe the original operation.
They can complete the [prelaunch abort](storage-provider.md#abort-a-first-realization-before-validation-starts).
Use the following administrative procedure only to decommission an identified,
isolated disposable installation whose installed broker lacks that capability.
It retires the whole selection. The old database may permanently say `running`.

1. **Establish the boundary.** Record boot ID, selected artifact and bootstrap,
   controller/owner/operation/request and target identities, journal digest,
   host and broker mount tables, original protected mountpoint, mount ID,
   parent, root, source, options and peer address. Pin the issuer, broker and
   separate parked owner by pidfd, start ticks, unit invocation and cgroup.
   Inventory descendant cgroups, manager jobs, sockets, listeners, workers,
   timers, service UID reservation and namespace aliases. Trace all original
   lock descriptions to their device/inode and identify every participating
   owner. Verify disjointness from production and other custodians. Record
   which owner must withdraw first. An unidentified user of either resource
   blocks the procedure.
2. **Preserve the preimage.** Use the original authenticated read path to
   record the operation and admitted jobs. Take a SQLite online backup of the
   selected control store including committed WAL. Check integrity, foreign
   keys and the original claim in the backup. Preserve the legacy operation
   store, immutable provider and parked-owner journals, selection, run-owned
   admission/park receipts and case unit fragments in a Root-only local
   evidence directory. Hash files and record original inode metadata. Keep
   the original stores, credentials and locks in place.
3. **Obtain case-specific authority.** Present the concrete units, mount
   geometry, lock, retirement order, executor termination method and evidence
   destination. Record approval separately. Establish exclusive administrative
   control of all ways to start or submit work to that case, including direct
   launchers. Inhibit case-specific issuer, provider, worker template, slot,
   recovery and activation units across restart. Preserve the parked owner's
   only withdrawal path and its UID reservation. Freeze the case issuer and
   broker. Confirm the freezes, no pending activation jobs and an empty worker
   slice. Repeat the evidence capture with both frozen, including consistent
   SQL and both mount views. Resolve any intervening admission before proceeding.
4. **Retire actual executors.** Under the approved decommission order, stop the
   exact issuer and broker cohorts. Where a held broker cannot drain, the
   approval must explicitly cover terminating its entire original isolated
   cgroup. Record each pidfd exit, recursively empty or removed cgroup, closed
   actor/worker endpoints, retired descriptor owners and absence of transient
   manager commands and future activation. If termination is delayed, keep
   the fence and wait for physical proof. Loss of the broker removes its
   volatile reservation and never establishes whether validation ran.
5. **Withdraw under exclusion.** With all admissions still fenced, acquire and
   retain the case's original archive lock without creating it. Verify the
   named inode before and after acquisition. Inspect current host and retained
   views for the exact captured mount, disjoint underlay, descendants, duplicate
   exports, stacks, aliases and other holders. With exclusive control of the
   mount namespace and manager, issue one ordinary unmount of that exact path.
   Reconcile the return with fresh kernel views and the manager. A busy mount,
   changed geometry, uncertain return or residual reference leaves the case
   fenced for investigation. Preserve the evidence of the attempt. Forced or
   lazy detachment cannot establish absence.
6. **Hand back in order.** After independent proof of first-mount absence,
   release the administrative lock description and use the other original
   owner's qualified withdrawal request. Check its actual closure, physical
   absence in independently opened views, both original lock inodes and the
   surviving unrelated scopes. Preserve an append-only administrative receipt
   with the original SQL state, unknown effects, authorization, evidence hashes,
   executor retirement and each physical result. Permanently retire this
   selection and prevent its restoration as a writer. A fresh reservation
   requires a second independent absence check for both designated exports,
   including other namespace projections.

If writers had already adopted work on the returned archive, inspect its
unfinished transactions under exclusive ownership before admitting a successor
Sync. Compare the read-only recovery plan with the original stopped-attempt
evidence, allocation and staging. An open enrolled publication or Sync run
requires its original scoped owner to reconcile it. Preserve each such journal
and the original control store when the plan reports `HFTXN004`. The new
issuer can inspect the archive while a case-specific disposition is pending.
See [recovery of jobs with frozen storage targets](#recover-a-job-with-a-frozen-storage-target).

## Rehearse with disposable services

The repository fixtures allocate owned temporary archive policy, synthetic mount
proof, API/private-verifier stores, locks, sockets, credentials and clients. Hub
responses are fixtures; no production manager, secret, NAS export or system setting
is used. The maintenance fixture exercises repair against original expectations;
the private worker fixture covers real socket delegation, findings and restart:

```bash
uv run --locked --extra server --extra mcp pytest \
    tests/unit/test_api_maintenance.py tests/unit/test_verification_executor.py \
    tests/unit/test_cli_operations_adversarial.py --no-cov
```

Fixtures deliberately damage only their owned archive paths. They configure each
service policy and client separately, rather than passing an alternate archive
`--config` to operational commands. They test uncertainty, exact result import,
refusal and no replay; they do not certify installed no-IP/SELinux/NFS behavior.
No loopback NFS server, production service name or host setting needs changing.

## Recovery acceptance

After separately approved restoration/recovery, require exact executor/receipt
reconciliation, no unexplained actionable/blocked transactions, full verification
clean/0, and status without outstanding degradation. A deliberately authorized
sync can then establish writer readiness; it is not mandatory on the guarded
installation and must never lift its restrictions. Finish separately with an
independent consumer copy pinned to one exact publication and full local path/
size/hash verification before serving. See [consumers](consumers.md) and the
[deployment acceptance checklist](deployment-centos-stream-10.md#acceptance-checklist).

### Recover a job with a frozen storage target

Read the job's v3 storage resource to identify its target, archive UUID,
storage spec version and digest. A stopped-worker recovery must reacquire
the original global lock and qualify that exact mounted target before
inspecting its journal, references, manifests or staging. An identical
repository and SHA on a healthy peer cannot supply this evidence.

On a running native installation, keep the selected API and broker alive.
Record the job ID, attempt ID and last acknowledged phase. Quiesce the
enrolled worker cohort using the installation's normal service controls.
Preserve the mount, original lock files and SQLite state. A worker waiting
on NFS I/O still owns its attempt until its exit and descendant drain can
be established.

The native recovery observer runs separately from the stopped cohort. Start it
after realization with a private read-only view of the admitted target, the
installed worker configuration and policy, and access to the original API's
private writer socket. The API retains the global archive lock. The observer
checks that the API holds that exact lock, qualifies the mounted target and
reads the stopped attempt's journal and publication evidence. The selected API
records the decision in SQLite. Before starting a replacement worker, read the
original job outcome and confirm the observer has drained. Keep an unresolved
attempt and its evidence available for further inspection.

For a native slot or recovery observer that exits with status 20, retain the
original unit's journal and check the selected issuer for a durable decision.
The native workers report terminal runtime exceptions with a bounded class
name and package source locations. A journal entry identifies an observed
failure. Acknowledged retirement and disposition still come from the original
issuer and its physical evidence.

With scoped claims, identify the original attempt individually. A claim for
another repository can have a higher epoch while both grants remain valid.
The controller must retain the original peer and cgroup pin for each active
attempt. A missing heartbeat marks that attempt uncertain and preserves its
repository hold. Before assigning a replacement, prove retirement of its
original worker and every producer and reconcile the frozen destination
and journal. A surviving child in a different session can keep the original
worker unit populated. A replacement with the same unit name has a different
cgroup inode.

For an admitted scoped transfer or Verify, preserve its capacity allocation
through the recovery observer's own exit. The observer reopens the frozen
target and compares the original plan and prepared receipt. It checks the
complete original worker session and each recorded transfer or hashing
child's session. The issuer checks its retained pidfds, the retired
original cgroup and the exact observer reply for that attempt. The
observer repeats the session checks while the issuer holds the archive
lock. Missing evidence keeps both the repository and its capacity held.
For a transfer,
it checks the single staging journal, spool length and member hashes, and
whether any publication appeared for the planned SHA. A closed private
spool with no publication can be relinquished after the original worker and
all delegated producers have joined. The recovery record identifies this
exact abandoned transaction. A retry uses a new transaction and reads the
source again. Existing staging-age and quarantine rules govern the original
bytes under maintenance exclusion. A missing receipt after
a producer was authorized, a partial spool, or an unexpected public effect
keeps the attempt held. The observer uses the allocation's original hash
slot. A completed private transfer alone supplies no terminal Sync result.

If the dispatching controller dies with a preparation outstanding, leave
scheduling paused. The original flock can become available while a worker
is still alive. The replacement's active-grant list can also be empty while
the original attempts remain unresolved in SQLite. Without the original
process and cgroup observations, enrollment exits with code 20. Preserve
the database, lock inodes and worker evidence. Returning an abandoned
scoped mode to global requires an empty durable and physical work set and
a fresh protected fence that includes the original controller.

For a mode change, close admission and dispatch and account for every
original attempt, its producers and the provider. An unresolved grant keeps
the transition paused. Preserve the original lock files, selected database,
queued jobs and recovery evidence through the switch.

For example, an installation may enroll a system service template named
`hfcache-job-recovery@.service`. Its protected unit runs the installed
`hfcache.job_target_recovery_runner` module with the original archive
configuration, selected storage policy, private writer socket, original lock
directory and `--attempt %i`. Run it outside the worker cohort with read-only
archive access, no database or Hub credentials, and a complete host process
view. The qualification must pin that unit's actual fragment.

As a local administrator, set `attempt` to the original attempt ID,
`native_python` to the approved installation's Python interpreter,
`qualification` to the selected `authority.jobs.qualification_file`, and
`writer_socket` to the host path of its private job writer socket. Start the
enrolled observer and authorize its exact process. Use the installation's
actual unit name.

```bash
systemctl start --no-block "hfcache-job-recovery@${attempt}.service"
"$native_python" -I -B -m hfcache.job_target_recovery_enroll authorize \
    --attempt "$attempt" --qualification "$qualification" \
    --controller-socket "$writer_socket" \
    --observer-unit "hfcache-job-recovery@${attempt}.service"
```

The enrollment command uses the protected native bootstrap at
`/etc/hfcache/storage-provider/bootstrap.json`. An installation with a separately
approved host bootstrap supplies its path with `--bootstrap`. The running API
must still hold its original observation of the worker it dispatched. If that
observation is unavailable, enrollment exits with code 20 and the attempt stays
held. Preserve the local per-attempt authorization alongside the job evidence.

If the observer exits before the API records a decision, read the original
job outcome first. For an attempt still awaiting inspection, start the enrolled
observer again and repeat the authorization command. Each authorization names
one observer process and its start time. Retain the earlier authorization and
use the same job and attempt IDs.

Database restore retains archived job specifications and their SQLite policy
records. Reconciliation checks each affected mounted target under its frozen
spec. If a required target or qualifying native profile is unavailable, the
database stays in restore hold. Preserve both locations and restore access
to the admitted mount before retrying reconciliation.

## Supplemental discovery during recovery and rollback

Historical tag snapshots and derived observations are independent atomic records,
not journals or integrity evidence. Preserve unsupported versions and ambiguous
temporaries; recovery never silently rebuilds them. Exact references/manifests
remain authoritative after repair, prune and purge, so leftover observations never
restore inventory or confidence. Current reads cannot reconstruct labels removed
before capture. Include supplemental files and the original tagged configuration
with reviewed backups, alongside both operation stores and scheduled handles.
[Observed old-binary behavior and guarded rollback](discovery.md#compatibility-and-operation)
distinguish strict old configuration/client refusals from readable generic stores
and ordinary inventory. Drain actual executors and retain exact handles before
any separately authorized switch; no evidence deletion or automatic replay.

## Retire historical original intent

The [original-intent protocol](job-recovery.md) provides a narrowly reviewed
Basic-own-key retirement path for historical requests. It preserves uncertainty
and original handles; retirement requires the protected profile prerequisites.
A missing receipt still means unknown. Only fresh actual-executor, worker,
protected-effect and original-lock proof can fence an old key; unavailable or
ambiguous proof remains Needs review with a concrete operator next step. A
durable retirement says Historical outcome unknown; request retired, preserving
original handles and all archive/configuration evidence. It never proves that
the old job did not run, clears pending protected outcomes, or repeats work.
Fresh typed Not admitted proof is likewise distinct from an admitted failed job.
Do not delete browser records, lock inodes or the permanent disposition file to
restore submission. Keep a compatible enforcing reader through rollback.
