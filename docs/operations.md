# Operating hfcache

Use the authenticated API client to inspect status, read reports and run
authorized archive work. Select your installed profile and credential first.
A held read-only guard denies archive jobs; a documented procedure does not
grant permission to remove it, change schedules or start workloads.

For an explicitly selected database authority, use [Save and Sync](web-ui/configuration-and-tags.md#save-and-sync-with-database-authority)
and [server-owned Jobs](web-ui/operations.md). The CLI uses the
[durable `jobs` commands](cli.md#jobs). Follow the
[authority runbook](database-authority.md) for protected backup, restore and
cutover. Legacy job submissions and original-handle procedures below apply to
the legacy profile; selected database authority retains compatible original reads.

## Choose the client and authority

For a provisioned rootless writer host, use its fixed wrapper and protected
client settings. A shell array preserves argument boundaries:

```bash
HF=(/usr/local/libexec/hfcache-client --client-config /etc/hfcache/client.toml --json)
```

For a native writer-local or remote reader installation, use an installed client
and its own settings instead:

```bash
HF=(hfcache --client-config "$HOME/.config/hfcache/client.toml" --json)
```

Choose one definition. Native Unix clients use `/run/hfcache/api.sock`; the
rootless endpoint is `/run/hfcache/api/api.sock`. Remote clients use
verified HTTPS with the configured public prefix. See [client setup](api-client.md).
The settings select a protected REST bearer pathname or named API credential;
never put its value in arguments. A reader needs no archive mount, archive TOML,
Hub credential or service UID. Writer capability is required for mutation.
MCP credentials grant only the separate [metadata tools](mcp.md).

## Read status and inventory

These reader commands perform authenticated HTTP and bounded archive metadata
reads. They do not contact the Hub, hash payloads, take the archive lock or create
operation receipts. Availability of the installed archive/policy is still required:

```bash
"${HF[@]}" status
"${HF[@]}" list
"${HF[@]}" list --revisions
"${HF[@]}" verify --estimate
```

Inspect `data.archive` for reachability, unfinished transactions, unknown entries,
quarantined bytes, deferred cleanup and degraded verification. A successful status
query can report a degraded archive; it does not turn an integrity finding into
exit 40. Confidence belongs to an exact SHA/publication instance. A reintroduced
revision or repaired instance must not inherit another instance's confidence.

Inventory includes archived unmanaged repositories; configuration removal never
deletes their data. Explicit selectors filter the combined configured/published
scope, including unmanaged rows. Status retains configured empty repositories.
Collection walks either finish with consistent archive/policy/publication identity
or fail explicitly at byte/page/scan bounds. They are not a global snapshot under
concurrent publication. Do not treat a partial walk as a complete inventory.
Reference locators are published-relative; manifest trees are archive-relative.
Bulk transfer remains the independent [consumer workflow](consumers.md).

Read a bounded page of domain run IDs, then inspect one returned ID:

```bash
"${HF[@]}" runs list --limit 20
"${HF[@]}" runs show -- '<run-id-from-list>'
```

`runs list` returns one page. Its `Run read metadata:` notice on stderr includes
`next_cursor`; pass a non-null value unchanged with `--cursor` for the next page.
`runs show` reads the durable report for the exact domain run ID.
Operation IDs identify admission/observation history; request IDs identify
individual requests. Neither substitutes for a domain run ID. The equivalent
HTTP resources are `GET /api/v1/runs` and `GET /api/v1/runs/{run_id}`.
See [metadata reads](api.md#metadata-reads) and [report formats](schemas.md).

For the separately selected indexed read profile, see [local database operations](database-operations.md)
and [observation freshness](discovery.md#indexed-observations). Legacy status and
metadata reads above retain live archive checks.

## Resolve uncertain work before starting more

For a managed realization that stopped before validation, observe the original
operation. The enrolled provider can abort through the original controller and
report the target unavailable after withdrawal. Check its durable closure
before submitting more work. See [provider recovery](storage-provider.md#abort-a-first-realization-before-validation-starts).

Each deliberate job has one nonsecret idempotency key. The CLI prints that key
before POST and operation ID after admission, even with quiet output. Preserve
both. HTTP 202 acknowledges durable admission, not successful execution. Default
CLI observation returns the exact terminal server Envelope; inspect `outcome`,
`exit_code`, errors and partial results. HTTP 200 on a result can contain failure.

If acknowledgement, connectivity or an observer is lost, look up the original
key under the same credential class. These reader-capable requests observe only;
they submit no job and do not mutate archive or receipt evidence:

```bash
"${HF[@]}" operations lookup -- 'original-key'
"${HF[@]}" operations show -- '0123456789abcdef0123456789abcdef'
"${HF[@]}" --wait-timeout 300 operations wait --after 12 -- '0123456789abcdef0123456789abcdef'
```

Use your saved handles, rather than these synthetic identifiers. Wait shares one
finite deadline across event/status/result reads, retries and sleeps. `--after`
resumes a sequenced cursor; retained-history gaps are explicit stderr diagnostics.
Ordinary progress requires both streams to be terminals and quiet mode off.
Warnings/errors and safety handles remain visible with quiet and JSON output.

`HFAPI020` retains the original key when POST acknowledgement is uncertain;
`HFAPI019` covers connectivity/observation timeout. Exit 20 stops observation;
accepted work may continue. `HFAPI018` protocol/identity failure likewise does not
establish execution outcome. Missing, expired or interrupted history never proves
nonexecution. Never use a new key to repeat uncertain work. An explicit identical
route/body retry with the original key is distinct from lookup and must preserve
that binding. No client automatically replays a mutation.

Client exit, browser closure or a stopped scheduled oneshot does not stop an
executor. Before recovery, mount changes, upgrade or rollback, identify exact
operations and [drain/reconcile the API and verifier](server.md#restart-and-drain).
Keep the verifier available for API outcome handoff, then drain it. A free flock,
PID, elapsed timeout or wrapper exit alone proves neither completion nor death.
Preserve both operation stores, scheduled pending handles and original lock inodes.

For a job submitted under `/api/v3/jobs`, read the job's `storage-scope`
link before investigating an outage. It identifies the admitted target,
archive UUID and spec version even if the Library destination has since
changed. Keep the original API, broker and mount available while a native
worker is missing. Follow the [stopped target job procedure](recovery.md#recover-a-job-with-a-frozen-storage-target)
before replacing the worker or requesting an unmount.

During a protected handover, leave the API, provider registration and original
lock files in place. New submissions and claims wait while active workers can
still report and drain. When a scoped preparation stops reporting, the
scheduler keeps conflicting work queued. Record the job, attempt, target
and original worker unit so recovery can check the process and any
surviving children. Return to globally
serialized scheduling only after all affected attempts have been reconciled.
See [archive ownership](archive-ownership.md#protected-control-plane-handover).

### Hand over a native archive controller

Use the protected, installed issuer capsule on a commissioned native manual
writer. Run these commands as the local host operator. Set `capsule` to
the enrolled artifact directory and `qualification` to the active worker
qualification file. Add `--bootstrap` with the enrolled bootstrap path on
a named test installation. Make these changes only in an owned fixture
while qualifying scoped preparation.

```sh
"$capsule/bin/python3.14" -I -B -m hfcache.archive_handover_enroll observe \
  --qualification "$qualification"
```

Read the current mode, archive identity, controller birth, dispatch state
and revision from the observation. Record a fresh 32-character lowercase
hexadecimal request ID. Use the observed revision to authorize the opposite
mode. Keep the issued ID and approval digest with the original observations.

```sh
"$capsule/bin/python3.14" -I -B -m hfcache.archive_handover_enroll authorize \
  --qualification "$qualification" --request-id "$request_id" \
  --expect-revision "$revision" --mode scoped --expires-seconds 120
"$capsule/bin/python3.14" -I -B -m hfcache.archive_handover_enroll apply \
  --qualification "$qualification" --request-id "$request_id" \
  --approval-sha256 "$approval_sha256"
```

For the return, observe the same issuer again, record a fresh request ID
and authorize `--mode global` with the new revision. After either switch,
require a completed receipt and independently observe the desired mode
and drained dispatch. Keep scheduled claims paused through inspection. An
approval can live for 1 to 300 seconds before acceptance. A lost reply
can be reconciled by delivering the same ID and exact digest to the
original issuer. A pending result calls for preservation and inspection;
retain every original approval, receipt, lock inode, broker and worker.
The database reserves the operation before the first receipt reaches disk.
An empty receipt directory can therefore accompany a real hold. Keep the
original directory identities and the selected database together. A running
configuration with operator control removed or redirected cannot resume an
outstanding delivery. Under the original enrollment, guarded startup can
recognize an already completed global return and release its delivery
reservation. A pending return still requires investigation.
One enrollment holds at most 64 requests. See
[recovery evidence](recovery.md#preserve-archive-and-control-authority).

On a writer commissioned with aggregate limits, use the same enrolled
operator and a fresh observation to resume work in the selected mode.
Start the role workers after the resume. The issuer checks the stopped
roles, settled deliveries, original interlocks and restore state before the
selected database accepts another claim.

```sh
"$capsule/bin/python3.14" -I -B -m hfcache.archive_handover_enroll resume \
  --qualification "$qualification" --expect-revision "$revision"
```

Before handback, run `drain` in place of `resume` with a fresh revision.
The response confirms closure to new claims. Wait for joined workers and
reconciled effects, retire the role units and observe the issuer again before
authorizing the global return. A lost dispatch reply requires a fresh
observation. Compare the controller birth, revision, mode and dispatch state
before issuing another instruction. The observation and dispatch operations
can never change archive mode.

Normally complete and observe the return to global mode before stopping
the issuer. Keep the original broker serving until the issuer has exited.
If systemd has already begun stopping a scoped issuer, use the same
`observe`, `authorize --mode global` and `apply` sequence while that
original process remains in `deactivating/stop-sigterm`. A successful
return lets orderly shutdown continue. If the issuer exits before its
reply is confirmed, preserve the original receipts and compare the
completed return, selected database mode and original lock evidence in
the stopped installation before resuming execution.

## Plan, diagnose and synchronize

Installed `plan` and read-only doctor accept a reader. Both are keyed jobs that
contact the Hub with installed executor authority and persist local receipt/
event/result history, while leaving archive data unchanged:

```bash
"${HF[@]}" plan model:organization/model
"${HF[@]}" doctor --read-only
```

Planning resolves immutable SHAs and expected size without payload download.
`0 B new` means the private cache has those bytes; it does not prove publication
or that sync will skip. Size the dataset quota and maintenance window from actual
repository plans, rather than a small historical benchmark. Read-only doctor
skips write probes/lock and reports unproven capabilities; it is not offline.
Ordinary `doctor` needs a writer, uses the archive lock and temporary health
artifacts, and remains subject to mount/sentinel/capacity/permission checks.

When the installation is accepted for writes, a writer can synchronize selected
configured repositories:

```bash
"${HF[@]}" sync model:organization/model
```

Sync contacts the Hub, uses cache/staging, hashes content, publishes ordinary-file
immutable trees and reports, and can rotate retention after successful publication.
It persists control history and takes the common writer lock. Successful earlier
repositories remain published if a later repository fails. Do not infer zero
archive effects from a nonzero aggregate exit.

Restricted repositories require installed `[hub] token_mode="required"`, an
explicit usable Hub source and whole-export authorization. Optional mode remains
public-only even with a token; missing required authority refuses before Hub I/O.
Deliver the Hub source to the API executor using its selected profile, separately
from the client's REST credential. Revocation prevents future fetches but does not
remove retained content. See [credential policy](configuration.md#7-credentials).

## Verify integrity

Estimation above is reader metadata/stat work, with no hashing, reports, archive
lock or confidence increase. Actual verification requires a writer and the private
no-IP/no-credential verifier. It is offline, takes the common lock, hashes payloads
and persists verification reports/catalog state and control history:

```bash
"${HF[@]}" verify --new
"${HF[@]}" verify --full
"${HF[@]}" verify --revision model:organization/model@0123456789abcdef0123456789abcdef01234567
```

Choose exactly one mode. `--new` can restrict to an existing sync `--run-id`;
`--revision` requires a full SHA. Missing/untrusted verifier status refuses before
fresh admission; there is no in-process fallback. A finding exits 40 without
repairing, pruning or rewriting manifest expectations. Preserve the exact report
and follow [recovery](recovery.md#integrity-failure-and-repair).

Full verification is required after corruption/scrub errors, snapshot/replica
restore, migration, interrupted publication, manual archive modification, repair,
publication-mode change or manifest-schema change. Size its read workload first
and coordinate with NAS scrub, SMART, snapshots and replication. Verification
cannot discover the NAS maintenance calendar itself.

## Preview and apply maintenance

For the browser workflow, use [reviewed archive maintenance](web-ui/maintenance.md).
It keeps explicit preview, confirmation and original-operation observation
separate from the server's fresh execution proof.

Every preview below is a reader-capable keyed job: it creates receipt/event/result
history and reads live metadata, although it changes no archive data. A preview
never grants later apply authority. Apply requires a writer, a separate request
and fresh scope/evidence under the archive lock. Read-only deployment restrictions
still apply to both inspection and workloads.

```bash
"${HF[@]}" prune --dry-run model:organization/model
"${HF[@]}" prune --apply model:organization/model
"${HF[@]}" purge --dry-run model:organization/old-model
"${HF[@]}" purge --apply model:organization/old-model
"${HF[@]}" quarantine --dry-run 0123456789abcdef0123456789abcdef
"${HF[@]}" quarantine --apply 0123456789abcdef0123456789abcdef
"${HF[@]}" recover --dry-run
"${HF[@]}" recover --apply
```

Choose exactly one of `--dry-run` and `--apply`; neither defaults. Review the exact
selection and current evidence before each deliberate apply.

Prune and purge require active target producers and verification pins to
drain. Under the maintenance owner, apply checks the current selection and
retained revisions again before opening a journal or deleting cache data.
If a publication or repair changed the proposed removal, inspect the new
dry run. A purge also rechecks for unexplained repository entries.
Repair and cache garbage collection also require the conflicting owners to
drain. A canceled job can still hold ownership until the controller verifies
that its worker and helpers stopped and reconciles the recorded effects.
An unresolved hold keeps the affected data in place for recovery.

Prune handles configured retention only. Three revisions is the default, five is
an explicit compatible policy. After reducing `storage.maximum_revisions`, review
and repeat one round at a time: each invocation removes at most one eligible
non-current revision per repository, ordered by immutable publication generation.
Current is protected. Disabled configured repositories may be selected; unmanaged
ones require purge. Failed upstream access never triggers deletion.

Purge requires explicit whole-repository unmanaged selectors XOR
`--all-unmanaged`; it refuses configured targets, SHA selectors and unexplained
layout. Each repository has its own transaction: earlier purges can stay committed
after later failure. Manifest and purge-reason audit evidence survives. Logical
bytes released are not physically reclaimable ZFS space; hardlinks, compression,
deduplication and snapshots affect physical allocation.

Quarantine cleanup takes explicit recovered publication-staging transaction IDs.
It proves the whole batch empty or redundant against freshly verified matching files in the repository's current retained publication
before removal, and preserves repair, unique, unknown and unfinished evidence.
Recovery resolves only unambiguous journal/checkpoint evidence and prefers
over-retention. See [transaction recovery](recovery.md#transaction-refusals).
No recovery workflow initializes an existing archive.

## Diagnose failures

| Outcome | Meaning and next step |
| --- | --- |
| Usage exit 2 | Fix CLI grammar; no command callback ran |
| 0 | Successful classified result, possibly warnings; inspect status and warning fields |
| 10 | Invalid policy/invocation or protocol identity failure (`HFAPI018`); inspect exact result and admission history before assuming no prior effects |
| 20 | Safety, transport or observation refusal; retain handles, establish execution state and diagnose mount/sentinel/lock/limits |
| 30 | Repository sync failure; inspect partial results and exact run report |
| 40 | Integrity findings; preserve evidence and original expectations; use the recovery workflow |
| 50 | Retention/repair failure; inspect transaction/audit evidence and preview recovery after quiescence |

| Symptom | Diagnosis |
| --- | --- |
| API unavailable | Check selected endpoint/socket, CA/public prefix and correct profile/manager; never fall back to local mutation |
| Verifier unavailable | Inspect exact API/worker status and protected listener/readiness; preserve active receipts and keep admission closed if liveness/outcome is unknown |
| HFAPI001 / 401 | Invalid, stale or wrong-interface bearer; MCP and Hub tokens cannot substitute for REST |
| HFAPI002 / 403 | Valid REST credential with insufficient capability; provision the required class |
| Invalid policy | Validate installed policy or an explicit candidate; candidate syntax and installed-authority compatibility are separate |
| HFAPI005 / response/page/scan bound | Fail incomplete collection; review source size/server limits rather than silently dropping rows |
| HFMNT002 / missing mount | Inspect the approved target's mount in the provider and executor views. Leave the exposed local directory empty. |
| HFMNT007 / archive identity | Compare the approved target and expected UUID with the sentinel on that exact mount. Keep the archive and original provider operation for review. |
| HFMNT017 / conflicting storage identities | Compare the two registered archive UUIDs and server filesystem IDs. A second name or nested path can still identify the same storage. Resolve the binding before retrying. |
| HFMNT010 / lock wait | Identify real executor/operation; never unlink a lock or infer completion from its availability |
| HFTXN001–004 | Preserve journals/filesystem evidence; use the refusal table in recovery |

Ordinary daemon logs belong to the API executor; actual verification logs belong
to the private worker. Scheduled native sync/verify services are observers, so
their systemd invocation ID is not the daemon's domain run ID. Join sanitized
closed-vocabulary events by request/operation/domain run identities. API verbosity
is restart-only; client `--verbose` changes local diagnostics. Selected rootless
services use the service account's user manager; native services use the system
manager. See [deployment profiles](deployment-centos-stream-10.md).

Manual full `sync` and `verify --full` use authenticated REST-backed clients
and preserve original operation identities. Scheduled observer unit status never
establishes their outcome. Every effect requires fresh selected-release proof and
explicit protected host permission; missing evidence refuses without changing
guards, masks or locks. A held guard denies archive jobs. Sizing and both Doctor
modes may contact the Hub and create receipts; full Doctor also probes archive
writes. Ordinary metadata/validation stays separate. Review
[the host permission contract](host-administration.md)
before provisioning; this source support grants no production workload authority.

## Warnings

| Code | Meaning | Response |
| --- | --- | --- |
| `HFDEP001` | Undeclared dependency detected in repository metadata | Add it to `declared_dependencies`, or configure the dependency as its own repository. Never downloaded implicitly |
| `HFWRN001` | Temporary over-retention: retained revisions exceed the configured limit | `recover --dry-run`, then `prune --apply` |
| `HFWRN002` | Logical prune committed, trash removal outstanding | Physical only; the revision is gone logically. `recover --apply` retries the cleanup |
| `HFWRN003` | Unknown files in an application-owned area | **Preserved, never deleted.** Identify them before removing anything by hand |
| `HFWRN004` | Stale staging directory | A run stopped part way and aged past `sync.stale_staging_age_hours`. `recover --dry-run` |
| `HFWRN005` | Free space approaching the configured reserve | Capacity work. Note ZFS snapshots hold blocks after an application prune |
| `HFWRN006` | Upstream repository unreachable | Nothing to do. Every local revision is preserved; this never triggers a prune |
| `HFWRN007` | Archived repository is not in configuration | Its revisions are kept. If removal is intentional, review `purge --dry-run` before `purge --apply` |
| `HFWRN008` | Retired repair instance past its grace period | `recover --apply` quarantines it |
| `HFWRN009` | Local Xet transfer cache exceeded its advisory ceiling | Writer-local disk, not the archive. Check `/var/cache/hfcache/xet` |
| `HFWRN010` | Verification may overlap storage maintenance | Reschedule one of them |

Warnings alone do not change a successful exit. Unknown data stays preserved.
Stale staging requires diagnosis, not automatic removal; retired repair instances
follow grace/quarantine rules. Xet cache warnings concern writer-local storage,
not the published archive.

## Scheduling and capacity

For the SQL authority, desired calendars are versioned resources under
[`/api/v2/schedules`](api.md#desired-sql-schedules). Read the current version before
saving a complete replacement with expected_version; a stale version conflicts.
The calendar stores an explicit IANA timezone, daily/weekly minute and weekly
ISO days. A missing spring-forward time is skipped; a repeated fall-back time
uses its first occurrence. Misfire `skip` admits only a due time within60seconds;
`latest` admits at most the latest missed firing and consumes the older interval.
Create/edit/resume starts from the current time rather than backfilling history.
Consumed UTC intervals never move backward, including after a wall-clock rollback.

Imported calendars retain exact source text/digest and remain disabled. Editing
desired state or restarting the controller does not qualify execution. Keep all
imported schedules disabled until a separately authorized operator transition has
drained and disabled predecessor systemd/application scheduling, qualified the
selected scheduler gate and approved the workload. Never run both authorities for
the same calendar. Read immutable due decisions to identify an admitted job;
do not infer firing or success from an enabled flag. Source-fixture scheduler
checks do not authorize a live transition.

Enable schedules only after profile-specific startup, credentials and workload
authority have been approved. Native scheduled services retain observation
handles and repeat finite windows;
stopping an observer preserves lookup-only recovery, never replay authority.

The separately provisioned native [host APIs](api.md#fixed-host-actions-and-original-outcomes)
operate only the sync timer and the proven original scheduled sync observer.
Replace/reset reload the manager and restart only a previously active timer;
pause/resume change activation without changing enablement. Resume can trigger
Persistent catch-up. A stopped observer leaves accepted API/worker work and its
pending observation handle intact. After a lost reply, read the original keyed
host outcome; do not replay changes or infer manager certainty from stored bytes.
Rootless schedule/observer controls remain denied when the installed profile
has no proven system-manager binding. See [Administration](web-ui/administration.md#schedule-observer-and-diagnostic-apis).

| Native timer | Calendar in America/New_York | Persistent | Random delay | Accuracy |
| --- | --- | --- | --- | --- |
| Sync | Daily 02:00 | true | 30m | 1m |
| Verification | First Wednesday of Jan/Apr/Jul/Oct at 04:00 | true | 2h | systemd default |

A oneshot already active at the next elapse consumes that trigger without a
second invocation. Persistent timers replay host-down misses, not busy-unit
triggers. Long syncs legitimately reduce observations; retained depth counts
observed revisions, not every upstream commit. Start timeout is infinite; the
common lock additionally serializes manual/scheduled writers. Default scheduled
sync lock wait is one hour and verification wait is 24 hours. A preflight/lock
refusal may have no domain run report; API receipt and sanitized logs still matter.

Pause only the appropriate timer under the selected manager after operator
approval. Stopping `hfcache.target` is not a pause shortcut: the native mount is
PartOf the target and may unmount. Never release mounts beneath live executors.
Persistent journald sizing is 1 GiB/one year; the optional failure-hook template
integrates monitoring. Neither logs nor readiness replace integrity verification.

Use [capacity/performance measurements](storage-requirements.md) after NAS/network/Hub-library
changes or before large repositories. Measure logical versus unique-inode bytes,
snapshot-held space and actual read/publication throughput; do not extrapolate
small idle-host results into a production quota or verification window.

## Supplemental metadata backup and compatibility

`published/metadata/tags/` preserves last writer-observed labels, including labels
of unmanaged retained repositories. Include it in reviewed backups: current
configuration cannot reconstruct removed or uncaptured history. Publication
observations under `published/metadata/observations/` are derived from exact
retained manifests and bounded static source inspection; they never establish
integrity confidence. Read requests do not capture or rebuild either family.
See [discovery](discovery.md) for current query/refresh interfaces and observed compatibility limits.

Supplemental records are independent atomic files. Interruption can leave mixed
observation times; preserve unknown/unsupported canonical records and ambiguous
temporary siblings. Never delete metadata to force an older binary to start.
Prune/purge may leave inert metadata, so growth is a documented storage cost;
there is no automatic garbage collector. Old tag-free configs stay valid, but
new config/layout/operation support needs a target-binary compatibility drill
and guarded executor drain/backup procedure before rollback.

Use existing protected client settings for local discovery and explicit backfill:

```bash
"${HF[@]}" search --scope configured --tag coding
"${HF[@]}" search --type dataset --tag science --format parquet
"${HF[@]}" catalog refresh --tags-only model:fictional/coding-model
"${HF[@]}" catalog refresh --technical-only --revision-scope retained
```

The fictional selector illustrates scope; use an actual configured or retained
identity. Refresh requires the REST writer capability and existing keyed operation
observation. A lost acknowledgement retains the original key/ID; lookup that
operation instead of issuing a new capture. Reads never refresh implicitly.
Repair captures its replacement publication independently; prune/purge remove
membership even when old metadata remains. See [rollback and backup](discovery.md#guarded-rollback-and-backup).

The server also captures an independently versioned README record
during joined sync/repair and technical refresh. `--tags-only` leaves it alone.
Missing README is normal; unsafe, unsupported, oversized or failed capture
retains a bounded warning without undoing publication. Refresh observation counts
continue to describe structured observations, so review warnings even when those
counts are complete. The bounded README source SHA check does not change
verification confidence. Preserve unsupported records and failed-write evidence;
never delete them to force replacement or rollback. See
[README capture, refresh and limitations](web-ui/readme-cards.md).
