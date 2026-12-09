# Operate the local database

The read index stores last-observed metadata on local disk. In the legacy profile,
archive manifests, references, configuration files and operation stores remain
authoritative. A selected database authority additionally owns Library intent,
jobs and their retained history; that state is not rebuildable from the archive.
Use [Select and recover database authority](database-authority.md) for its drained
migration, protected backup, paused restore and downgrade procedure. The derived
index procedures below cannot replace an owned database.

An index result does not certify that storage is reachable now. Start with
[indexed freshness](discovery.md#indexed-observations) and the
[read-profile contract](api.md#indexed-read-profile).

## Prepare local storage

Choose a dedicated local ext4, XFS, Btrfs or ZFS path outside both the archive and
operation state. Provision its parent for the service account using your normal
host procedure. Do not use an NFS share, network filesystem, container overlay or
RAM-backed filesystem. The database and WAL/shared-memory sidecars stay together.
The application requires its leaf directory0700 and ordinary single-link files0600,
owned by its effective service identity. It refuses unsafe preexisting state rather
than changing permissions or removing files.

Select the restart-only settings in the separate server TOML:

```toml
[read_index]
profile = "indexed"
directory = "/var/lib/hfcache/read-index"
```

Use a matching indexed client/artifact before enabling indexed browsing. Selecting
local persistence alone does not prove that import or transport activation is ready.
The [server reference](server.md#read-index-settings) defines resource limits.
No archive initialization, mount changes or new job authority follows from selection.
Existing deployment templates retain the legacy default. A container needs an
approved writable mount from local persistent storage at the selected directory.

## Import or refresh the index

Start the indexed controller with its installed archive policy and the configured
NFS mount available. Collection starts in the background after service startup.
It checks the exact mount, archive UUID and metadata identity, then stages and
selects a catalog.
The first indexed read stays unavailable until a coherent inventory is selected.
After that, the controller checks for changes at the configured interval. Browse
normally while it works. A read never starts or waits for a collection attempt.

Restart with the same index directory to request a startup reconciliation. The
existing selected catalog remains usable while a replacement is staged. An
unchanged scan advances the observation times without restarting catalog paging.
Completed commands sent through the server normally prompt an earlier scan.
The command result remains the source for execution status. A missed notification,
direct CLI operation or external edit is discovered by periodic reconciliation.
Reconciliation imports available metadata. It cannot repair an artifact or raise
verification confidence. Use the [recovery runbook](recovery.md) for archive repair.

## Diagnose stale or incomplete data

Compare the last inventory, supplemental metadata and report observation times.
An unavailable mount, changing source, unresolved transaction or exhausted budget
can leave the previous catalog visible with qualified freshness. A malformed
supplemental record can make its domain incomplete while the coherent inventory
remains usable. Earlier observations retain their original evidence and times.
Do not infer retirement, report deletion or verification success from the gap.

Read-index health describes collection and the most recent successful observation.
Capacity and verification estimates can have different timestamps from inventory.
An estimate uses observed file metadata and the last measured throughput when
available. Use the existing live readiness and diagnostics procedures to check
whether the archive is safe for commands now.

Check the configured archive identity, normal mount diagnostics, and the read-index
limits if repeated attempts cannot finish. Resolve unfinished archive work through
the existing operator workflow. For a blocked storage call, indexed browsing can
continue while the single collector waits for the call to return. A late result is
discarded. Repeated failures delay the next attempt. See the
[server limits](server.md#read-index-settings) and
[archive recovery](recovery.md).

Repeated SQL or response-budget refusals need different diagnostics from a failed
background collection. Record the selected read profile, observation generation,
requested filters/facets and page size with the configured limits. A refused query
does not establish that its matching archive scope is empty. Compare the request
with the bounded indexed-read fixtures in the [development guide](development.md).
Keep original error evidence when investigating writer or checkpoint failures.

Library, search, facets, repository detail, variants and exact manifest
header/file/dependency pages can reuse immutable generation-scoped results in
bounded controller memory. Each read still opens a current SQL snapshot, loads
health and checks its current authenticated visibility scope. A cache hit can
therefore display a newer stale or unavailable observation around the same retained
facts. Health, capacity and estimates retain their independent observation paths.
Failed reads are not cached. Performance diagnostics must report hit/miss counts
and uncached/cold measurements with warm timings.
Use [Measure indexed browsing](read-index-performance.md) for reproducible owned
commands, resource limits and artifact interpretation.

An indexed response must fit its byte budget and remain visible under the current
credential registry before delivery. A newly learned secret can make presentation
unavailable even when the catalog is unchanged. Preserve the refusal and retry
through the normal authenticated client. Do not treat it as an empty archive or
increase collection limits to address a presentation refusal.

## Verify the runtime

Inspect the linked library using the exact release interpreter. For example,
inside the matching application image:

```bash
/opt/hfcache/.venv/bin/python -c 'import sqlite3; print(sqlite3.sqlite_version)'
```

The indexed profile requires SQLite3.51.3 or newer, including the upstream
[WAL-reset fix](https://www.sqlite.org/wal.html). The reviewed pinned development
runtime links3.53.1; inspect every built runtime independently. Python's version
alone does not establish its SQLite library. Startup verifies WAL, foreign keys,
FULL synchronous, bounded busy handling and controller-owned checkpoints. Unknown
schema/application identities, migration checksums and wrong archive UUID refuse.
A second controller is refused even if its daemon lock is different. Preserve
the original owner-lock inode with the directory; replacing it is not recovery.
Startup also qualifies the runtime's separation between submitted SQL and fixed
owner controls under the same startup deadline. A failed qualification refuses
readiness without accepting application units. See [decision 170](adr/decision-170.md).

## Diagnose a refused writer

Retain the original problem code, configured limits and exact installed Python/SQLite
identity. A pinned reader can cause a bounded WAL-pressure refusal; let that reader
drain through the normal owner procedure. Ordinary SQL or budget refusals retain
later-unit recovery when rollback succeeds and strict authorization remains
established. Checkpoints keep the main strict authorizer installed and use one
private fixed-PRAGMA handle on the same writer thread. Existing WAL-pressure,
busy and deadline refusals retain their original meaning; a checkpoint return
alone does not prove the WAL was truncated.

A missing owner-control authorization observation or failed callback installation,
removal or restoration closes the writer immediately. Retrying against that owner
cannot restore its integrity. Stop and fully drain the service through its normal
procedure, preserve the database and all sidecars, and investigate the exact runtime
before an approved restart. Keep the original owner-lock inode. Use the
[derived-index preservation procedure](#preserve-a-refused-index) only for a derived
index. For selected intent/jobs, follow [authority preservation and recovery](database-authority.md)
and keep the selected state; publications cannot rebuild its intent or history.

Preserving or verifying legal historical authority does not reapply today's
admission ceiling to work accepted under larger finite limits. New admission may
refuse capacity while that history remains valid and backupable. Provider records
retain separate immutable request/claim/outcome graph checks; an inert legacy
placeholder never becomes executable merely because its backup verifies.

Provider graph validation includes bounded private native identity and frozen
execution-context bodies, exact claim/spec references and stable retained
physical cores. Both tables' UTF-8 bodies and fixed overhead count in shared
actual usage and accepted future reservations. Accepted owners retain capacity
for their exact outcomes during admission holds. Preserve this history across
unmount, outage, disable, retirement and restore; never erase it to manufacture
room or empty inventory. Older authority starts identity-unknown: migration may
not invent physical facts from approved exports, names or health. SQL backup
verification alone establishes neither current host custody nor a provider profile.

For a first-realization abort, retain the version 2 compound absence report
with its failed result and unavailable health row. A restored reader must
verify the original claim, its prelaunch disposition and physical absence
evidence. See [provider recovery](storage-provider.md#abort-a-first-realization-before-validation-starts)
and [rollback compatibility](deployment-centos-stream-10.md#rollback-compatibility).

If native close has an unknown result, retain the handle and original owner lock
with admission closed. The normal serialized owner-close procedure can retry only
the maintenance handle after its writer thread terminates. Main retains its
creator-thread restriction; an unknown main close result requires process
recovery, and caller close refuses without releasing ownership. A wrapper may
have raised after native close completed; preserve that uncertainty rather than
opening a replacement handle or discarding the lock. The process retains an
unresolved owner/handles/lock in fatal quarantine, at most one entry per owner,
even if startup failed without returning an owner. There is no eviction of
unresolved entries to meet a global cap. This includes a failed maintenance-close retry;
discarding the failure does not establish a safe close. Use
the approved process recovery procedure. See the
[checkpoint-role contract](adr/decision-170.md#checkpoint-role-amendment-2026-11-13).

A failed response can follow an actual durable COMMIT. After recovery, observe the
[same job or original request key](jobs.md#admission-and-identity), or the current
Library resource version, before submitting another change. A missing acknowledgement
does not establish rollback. Preserve the original outcome and reconciliation
evidence; source qualification grants no installed rollout or authority transition.

## Diagnose a refused read

Record the problem code, exact installed runtime and configured read limits.
Every indexed request reads fresh health in a new transaction, including a
catalog-cache hit. Fixed health queries omit unused SQLite callbacks. The
storage-qualified query reads the Library intent witness and requested target
existence alongside the selected health rows, applying the request's visibility
predicate to private storage metadata before returning its visibility bit.
General queries install the exact cohort within the same lease and budgets.

A failed or interrupted lease retires its native reader. When native close
succeeds, later requests can obtain a fresh reader within the original pool
limit. A failed close retains the handle/control record and database ownership
and closes new admission; use the normal service drain and close retry. Preserve
selected state and sidecars through the existing authority procedure. Reader
retirement does not fail an admitted durable job or replace its outcome.
See the [read-role amendment](adr/decision-170.md#read-role-amendment-2026-11-13).

## Preserve a refused index

Stop and fully drain the owning service using its normal procedure. Preserve the
entire index directory and all sidecars for diagnosis; never copy just the database
while its writer is active. Do not delete unknown files or overwrite a future schema
to make startup pass. An interrupted forward migration rolls back its transaction.
A failed first import can leave staged rows. Startup reconciliation retries from
authoritative metadata and removes only unselected derived membership in bounded
batches. If the index itself is refused, preserve its directory and select a new
empty owned index directory for a separately requested rebuild. That index stays
unavailable until it has its own usable catalog.
An incompatible WAL remains intact on refusal; SQLite may update transient
shared-memory read marks. Archive evidence and existing operation stores must
remain untouched.

For a consistent live backup use the SQLite [backup API](https://www.sqlite.org/backup.html)
through an explicitly owned maintenance path; copying one live main file omits WAL
state. No automatic backup, restore, downgrade or cleanup is performed at startup.

### Check a derived-index backup

Use a private backup destination and a read-only source transaction with SQLite's
backup API to retain one logical image while the controller continues writing.
Keep its archive/controller identities, schema history and observation clocks
together. Protect the resulting image as metadata evidence.

For a same-lineage reopen, first drain the original controller and retain its exact
owner-lock inode. Preserve the original known database and sidecars as diagnostic
evidence before selecting the complete backup image in that original directory.
The owner-lock binding deliberately refuses a copy opened under a fresh lock.
Unknown files and incompatible schemas require the preservation procedure above.
Archive snapshotting and authoritative operation recovery continue through their
existing separately coordinated runbooks.

The owned [database resilience tests](../tests/unit/test_read_resilience.py) exercise
online backup with concurrent readers/promotion, interrupted backup, exact reopen
and refusal under a fresh lock. Reproduce that local drill with the locked
development environment before changing an installed recovery procedure.

## Return to legacy reads

Drain the indexed controller, select `profile="legacy"` and remove the inactive
`directory` setting, then restart with matching legacy clients. Preserve the index
for diagnosis. Legacy reads still need archive access and retain their live
filesystem checks. This switch never changes configuration/job authority, replays
operations or moves payloads. Production rollout requires separate authorization.

## Preserve database-owned configuration

A database containing `configuration_owner` data holds saved intent and audit,
even before deployment cutover. It is no longer disposable derived state. Do not
replace it with an empty read index, rebuild from archive metadata, downgrade to a
four-migration reader or export TOML as a substitute for its recovery history.
The resource API does not select the deployment profile. Follow the separate
[migration and fenced restore runbook](database-authority.md). Existing derived-index recipes
above apply only to stores without owned configuration/jobs.

Use database-aware consistent backups and retain the original owner-lock lineage,
schema metadata, all authoritative tables and sidecars. Keep credentials in their
separate protected sources. An export of current Library intent is administrative
interchange only: it omits tombstones, audits, historical versions and jobs. Save
and export do not prove artifact or scheduler drain. Any restore of owned state
must remain execution-paused until stopped-owner/fencing and artifact reconciliation
are established under a new execution identity with preserved claim high-water
and protected bootstrap. Do not use the derived-index
same-lineage reopen drill as proof of authoritative restore safety.

## Preserve admitted jobs and bindings

Migration6 stores a complete admitted graph: immutable specification, normalized
items, principal-bound key, first event and permanent seal. Compact terminal
summaries and bindings survive verbose-history expiry. Never delete/recreate a
database, key binding or seal to clear a queue or recover capacity. A missing old
receipt is not evidence that its request never ran.

Only the controller's bounded retention procedures may remove public event
prefixes or validated expired terminal events/results. Public events retain at
most 256 entries/1 MiB per job, with a permanent floor and an explicit resnapshot
requirement for older cursors. This pruning does not expire the original result.
Verbose terminal expiration validates known specifications, complete retained
history, result bytes, digests and domain identity for the whole eligible batch
before one guarded deletion; malformed/future/uncertain evidence remains.
Retention does not delete Library versions, job specifications, items, compact
outcomes, worker message/ACK/effect evidence or submission fences. Save/interchange
export still omits these and cannot substitute for a database-aware backup.

For a job admitted through `/api/v3/jobs`, follow its [v3 progress, result and
storage scope](api.md#target-aware-durable-job-requests). For an original
`/api/v2/jobs` admission, use
`jobs list`, then `jobs show JOB_ID` or `jobs progress JOB_ID` from a fresh
configured client. `jobs watch JOB_ID` follows that same job to its original
committed result; reconnect needs no browser registry and submits no new work.
A gap requests a new snapshot, while a missing/expired verbose result leaves the
compact outcome intact. See [job observation](cli.md#jobs) for exact commands and
[progress meaning](jobs.md#read-progress-and-reconnect) before interpreting bytes
or a worker heartbeat.

The protected selector and private maintenance commands enforce explicit
drain/import/backup/verify/cutover and paused restore. Keep the complete newer
authority and actual stopped-owner/artifact evidence; a restored empty queue
cannot authorize resume. The [authority runbook](database-authority.md) describes
the supported release limits. Derived-index rebuild recipes must not touch an
owned Library/job database.

Keep the protected provider journal with the stopped-owner and artifact
evidence. The SQLite backup covers the authoritative database. Its restore and
retention procedures cannot rewrite or expire provider context sidecars, their
paired admissions, or native events. Reconcile incomplete pairs and every
provider effect newer than the restored snapshot before allowing execution.
See [provider recovery](storage-provider.md) for the journal boundaries.

## Upgrade a selected schema14 owner

Use the protected freeze, prepare and publish procedure with the matching
schema15 maintenance release. Root verifies the protected preimage and
publishes the selected marker. The existing service SQL owner applies
migration15 and preserves the original authority identity, work history and
checksums for migrations 1–14. Keep the predecessor binary, selector, preimage
and verified new backup for recovery review. Keep migrated schedules disabled.
See the [selected schema upgrade contract](database-authority.md#selected-schema-upgrade-contract).

If preparation fails before commit, verify the actual schema and frozen owner
before retrying the same guarded proposal. An uncertain exit keeps the
authority held until reconciliation. The old binary refuses a selected
schema15 database before opening it. The verified schema14 preimage remains
recovery evidence for the protected procedure.

The metadata upgrade changes neither archive content nor the provider's
installed qualification. Schema15 backups retain the original checkpoint,
full identity evidence and active or uncertain claims. After restore, prove
native executor and mount state before resuming work.

## Upgrade a selected schema15 owner

Schema16 retains every schema15 migration checksum and adds a permanent
absence record for a failed first storage-target realization. Use the
protected selected-schema upgrade with the matching schema16 maintenance
release. Freeze the active selection and retain the verified schema15
preimage before preparing the successor with the service SQL owner.
Publish the verified schema16 image and selector under the same protected
proposal. A selected schema15 controller can run with its matching binary
until freeze. The successor requires the newly published schema16 marker.

After a preparation interruption, inspect the actual database version and
retained images while the selection is frozen. A precommit rollback leaves
the schema15 image available for the same guarded proposal. A committed
successor requires the documented publish or repair procedure. Restore
schema16 backups with schema16 maintenance. A populated restore preserves
the original failure and its scoped absence evidence and enters restore
hold. Reconcile the native journal and mounts before releasing restored
work. Keep the predecessor binary and its verified preimage together for
reviewed recovery.

The structural check captures operation and proof rows inside one read
snapshot and decodes their immutable bodies after returning the reader.
Choose the selected service's result-byte, result-row and query-time
settings for the actual retained history before upgrade. The maximum
provider history can exceed the default 8 MiB result budget. A budget
refusal holds startup or maintenance. Verify the same settings with an
owned copy before publishing the selector.

## Upgrade a selected schema16 owner

Schema17 stores both unsigned halves of the NFSv4 server filesystem ID.
Freeze the selected owner, retain the verified schema16 preimage and prepare
the successor with schema17 maintenance. The migration checks each retained
physical identity against its evidence and preserves the original row values,
receipt bytes and migration checksums. A conflict rolls back preparation.
Keep the verified preimage and its matching maintenance binary together.

Publish the verified schema17 image and selector through the protected
upgrade procedure. Use schema17 maintenance to verify or restore its backup.
Restore stays on hold while the operator reconciles the native journal,
executor drain and actual mounts. A retained VFS identity continues to use
its original comparison method. Registering a destination or upgrading the
database leaves existing archive copies at their recorded locations.

## Upgrade a selected schema17 owner

Schema18 retains schema17's physical IDs and all migration checksums. It adds
a second permitted record to the existing first-operation absence table.
A confirmed initialization can now record that the creator inspected a
pre-existing child before attempting mkdir and the ordinary helper released
the original control mount. This record, the unavailable observation and
its failed SQL result commit together. The next provider claim can exclude
only this proven absent operation from its inventory. An unverified attempt
still counts as possibly realized.

Freeze the selected owner and verify the complete schema17 preimage with its
matching maintenance wheel before preparing the schema18 successor. Keep
the original image and selector for the documented protected rollback
procedure. Publish the prepared successor and its verified backup through the
selected upgrade. The schema17 binary refuses a selected schema18 database.
Use the matching schema17 release to examine or rehearse recovery from a
copy of the preserved schema17 preimage. Restore of a schema18 backup stays
on hold until the retained native journal, actual executor and mounts have
been reconciled.

## Upgrade a selected schema18 owner

Before selecting a successor, use the [selected database artifact
compatibility table](deployment-centos-stream-10.md#selected-database-artifact-compatibility).
The exact artifact, schema, profile and retained backup decide whether the
transition may proceed.

Freeze the selected owner and verify a complete schema18 preimage using its
matching maintenance release. Prepare and publish schema19 through the
protected selected upgrade. Keep the preimage, matching binaries, original
owner lock, selector and validated backup together. A schema18 reader or
writer refuses the upgraded database. Use its original preimage for a
rollback rehearsal. For a selected stock rootless release, keep activation closed
and follow the [stopped stock upgrade](containers.md#stopped-selected-stock-upgrade)
to bind the published schema19 successor to its matching release.

Schema19 admits jobs that explicitly name their target-aware format. It
preserves older specifications, principal-scoped keys, reports, retry
relationships and the original global execution slot. Per-target physical
reconciliation uses each job's admitted storage spec. A missing target
retains the restore hold. Restore compares checkpointed Verify publications
and their manifest digests on the admitted target, including older revisions
and repositories outside the current Library. See
[job recovery](recovery.md#recover-a-job-with-a-frozen-storage-target).

## Upgrade a selected schema19 owner

Drain the original service, worker and provider owners, retain their original
guard paths and preserve the complete schema19 preimage. Use the protected
upgrade freeze, prepare and publish procedure with the matching predecessor
and successor maintenance releases. Schema 20 appends a global execution
mode, an open handover hold and empty scoped-grant history. Every existing job, attempt, message,
epoch and publication keeps its identity. Reopen the selected successor with
its renewed protected enrollment. The schema19 release refuses schema20.
A rollback requires the verified predecessor image and compatible release
under the original fenced owner. Copying a lock does not reproduce custody.

## Upgrade a selected schema20 owner

Drain the selected owner and use the protected freeze, prepare and publish
sequence with the complete predecessor image. Schema 21 preserves the first
twenty checksums, every scoped grant, the mode and the handover hold. Renew
the protected enrollment for the new selected schema. Capacity and scheduler
metadata start empty, with a zero observation revision. An unresolved old
attempt holds new allocations until its original producers and effects are
reconciled. A restart or an elapsed lease never credits its space. A restored
image retains scheduler state and physical obligations under paused dispatch.
See [scoped capacity and scheduling](database-authority.md#scoped-capacity-and-scheduling).

## Upgrade a selected schema21 owner

Drain the selected owner and preserve the original protected selection,
lock and complete verified preimage. Use the protected freeze, prepare and
publish procedure with the matching maintenance artifacts. Schema 22
replaces the capacity proposal insertion guard. Previous attempts,
allocation bytes, digests and retirement obligations retain their identity.
Renew the protected enrollment for the successor before starting its API
or provider. Binary rollback requires the verified compatible preimage
under the original fence with intervening work reconciled.
