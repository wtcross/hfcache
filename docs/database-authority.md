# Select and recover database authority

Database authority owns saved Library configuration, durable jobs and their history.
This transition preserves the existing archive UUID and publication engine. It does
not move model bytes, initialize an archive, change mounts or grant host privileges.
Use a separately authorized maintenance window for an installed transition. Source
fixtures and a passing development gate do not qualify an installed writer.

## Prepare the transition

Retain the exact current release and protected bootstrap/credential references.
Inventory supported configuration, receipts, submission dispositions, scheduled
observations and protected host outcomes before changing an owner. Unknown formats,
changing source bytes, incomplete identities and unavailable original evidence stop
the transition. Preserve the original files and their provenance; never reconstruct
a runnable command from an old route or request digest.

Freeze old admissions, configuration installation and scheduling. Drain the actual
API, archive executors, verifiers and scheduled observers, including descendants.
Hold their protected startup/write interlocks and the original archive exclusion
through the switch. An exited wrapper, free lock at one instant, expired lease or
stored “drained” flag is insufficient. Keep old timers disabled. The source tool
requires fresh stopped-owner/cohort qualification; installed process, service,
credential and filesystem confinement must be established independently.

The service qualification names the six original runtime interlocks: legacy API
state, actual API lifetime startup, archive writer, companion, writer instance and
verifier instance. Root phases that can encounter configured, present or imported
host-helper state additionally require the original
`/etc/hfcache/.configuration.lock` and `/etc/hfcache/.host-actions.lock`, both
root:root0600. A helper that passed its earlier selector check can still be inside
an effect; closing the selector alone cannot exclude it. Root holds both original
inodes through source capture and publication. Missing or unsafe originals require
separate provisioning and drain; the tool never manufactures replacements as proof.

Host-bearing root phases use the fixed protected descriptor
`/etc/hfcache/authority-maintenance-qualification.json`, which qualifies all eight
interlocks and the actual stopped cohort. The service retains its independently
readable six-role `authority.jobs.qualification_file`; it receives no access to the
root locks. A disabled server helper setting does not establish absence of an
independently installed helper. Even a supported no-host profile needs fresh complete
runtime qualification. Source fixture constructors cannot authorize an installed
profile or replace this descriptor.

Create a protected, database-aware backup plus protected original-store backups.
Copying a live SQLite main file alone can omit committed WAL state. Use SQLite's
[online backup API](https://www.sqlite.org/backup.html), verify the complete image,
and retain schema checksums, archive/controller/owner-lock identities, owned history
and the migration inventory together. Credentials remain separate protected sources.
An archive snapshot and a database snapshot can describe different moments.

## Import and select one owner

Import into an unselected generation. The resumable migration ledger binds exact
source versions, identities, counts and digests; an identical repeated phase observes
its earlier result and changed bytes under the same source identity conflict.
Configuration initialization and its migration provenance commit together. Legacy
terminal outcomes retain their original bytes and identity. Interrupted, incomplete
or uncertain outcomes remain inert unknown history, with original submission
namespaces permanently closed. Imported schedules retain provenance and stay disabled.

Verify every imported family, Library aggregate, preserved key and backup before
selection. The protected selector outside SQL binds this verified generation and
bootstrap. Cross-file crash windows remain closed until the exact prepared
transition is verified and finished. After selection, current product configuration
comes from SQL. Protected endpoint trust, credentials, paths, listeners and host
bindings still come from deployment bootstrap.

A selected server requires the existing matching database. A missing, corrupt,
future, mismatched or incompletely selected database stops startup; it never creates
an empty replacement or returns to TOML. Old installation/admission/schedule paths
must remain fenced. Exact legacy observations remain available, but a new Sync uses
the durable job interface and namespace. Do not translate an incomplete old receipt
into a job or start a second legacy archive runner.

Protected host diagnostics and exact original outcome observations retain their
existing administrative/helper checks. All new legacy host effects, including
observer-stop, whole-TOML installs and old-timer changes, are blocked after
selection. Drain the original observer cohort before cutover. Its files remain
historical sources; starting a legacy runner would rewrite interrupted receipts.
Use durable job cancellation for new jobs. Stopping observation never proves
termination of an archive executor.

### Private maintenance commands

Use the matched installed release's `python -m hfcache.database_admin`, with a
protected server configuration that already describes the intended database profile,
credential references and service owner. This is a local operator interface; it is
not a public REST, browser or MCP command. There is no public qualification override.
The [source plan example](../tests/fixtures/schemas/authority-source-plan.json)
shows the strict input grammar; replace its fictional paths with the reviewed exact
originals. Inventory never discovers arbitrary credentials or invokes a host helper.

Provision protected parent directories and approved root/service read custody
separately. Root raw-store backup/workspaces are root-only0700 with0600 leaves.
Service workspaces and database state belong to the approved service UID. Root
proposals expose only the nonsecret delegation/attestation needed by that service;
raw protected host originals, credential material and backup bodies remain private.

Before `prepare`, verify that the approved service UID can read and traverse each
ancestor directory of its backup output. The backup opens each ancestor with
`O_RDONLY | O_DIRECTORY`, so search permission alone is insufficient. Scope any
additional access to the service account and give it write access only within its
own branch. Keep the root-only and service leaves private under their respective
owners.

Storage-provider bootstrap, protected program/source approvals and effect journals
also remain outside SQL backup authority. Preserve and reconcile those protected
host inputs separately; restoring rows cannot recreate their custody or authorize
execution, mount effects or input-file cleanup. See
[provider security](storage-provider.md#keep-blocked-work-owned).
SQL backup retains immutable private physical-identity history and frozen claim
contexts alongside requests, claims, results and target references. These rows
are metadata authority and historical observation, not live mount/process/gate
custody. Preserve their exact native, boot and selected-epoch provenance through
restore; reconcile actual effects under the restore hold before new mutation.
Use new output directories for each inspection. Preserve command JSON, immutable
proposals and all original/partial artifacts together. Commands return `status:held`
and a nonzero exit when a prerequisite cannot be established.

For example, after the independently authorized drain and provisioning, choose one
fresh32hex transition ID and use these three phases. Run `freeze-bootstrap` and
`publish` as root; run `prepare` as the configured service account. These example
paths require the reviewed custody above; the commands do not provision it.

```sh
python -m hfcache.database_admin --server-config /etc/hfcache/server.toml \
  inventory --source-plan /etc/hfcache/authority-sources.json

python -m hfcache.database_admin --server-config /etc/hfcache/server.toml \
  freeze-bootstrap --transition-id 0123456789abcdef0123456789abcdef \
  --source-plan /etc/hfcache/authority-sources.json \
  --raw-backup /var/lib/hfcache-transitions/root/raw-sources \
  --pre-backup /var/lib/hfcache-transitions/service/pre-import \
  --final-backup /var/lib/hfcache-transitions/service/selected-image \
  --service-proposal /var/lib/hfcache-transitions/service/prepared.json \
  --workspace /var/lib/hfcache-transitions/root/initial-inspection

python -m hfcache.database_admin --server-config /etc/hfcache/server.toml \
  prepare \
  --root-proposal /etc/hfcache/.authority.json.0123456789abcdef0123456789abcdef.proposal \
  --workspace /var/lib/hfcache-transitions/service/import-inspection

python -m hfcache.database_admin --server-config /etc/hfcache/server.toml \
  publish \
  --root-proposal /etc/hfcache/.authority.json.0123456789abcdef0123456789abcdef.proposal \
  --proposal /var/lib/hfcache-transitions/service/prepared.json \
  --workspace /var/lib/hfcache-transitions/root/final-inspection
```

`freeze-bootstrap` persists the exact root proposal and protected original-store
backup, then closes the external barrier before service SQL preparation.
`prepare` takes the service write owner, freezes native admission, retains a
pre-import image, imports/verifies/selects the exact generation and seals a final
whole-database backup/proposal before closing SQL. `publish` obtains fresh root
qualification, verifies the quiescent live database through a private read-only
replica and publishes the selected marker. Root never opens the service database
as a writer or creates SQLite sidecars beside it.

The phase commands support `--dry-run` to inspect prerequisites without completing
the transition. Inventory is inherently read-only. A dry run does not establish
future fencing. `status --workspace NEW_DIRECTORY` and
`history --workspace NEW_DIRECTORY --after 0 --limit 100` inspect native state
under the appropriate current qualification; `history --output NEW_PRIVATE_FILE`
retains the full private page. Routine public job observation remains available
through the job API/CLI. Private status must not open a competing live controller.

For an interrupted initial empty/partial marker, run root
`repair-bootstrap --root-proposal EXACT_PROPOSAL --workspace NEW_DIRECTORY` only
after reacquiring all current prerequisites. It preserves the original partial
inode/bytes and finishes only the exact known proposal. Repeating a phase must use
the same exact immutable inputs; unknown complete JSON, changed sources, unknown
partial backups or mismatched proposals remain held for review. Never remove the
selector to escape an interruption.

If selected maintenance stopped after persisting its root proposal but before
publishing the frozen marker, root uses the same guarded repair implementation
through `repair-freeze --root-proposal EXACT_PROPOSAL --workspace NEW_DIRECTORY`.
It verifies the exact live native graph, original selection/cutover and current
root qualification before closing that prepared intent. It cannot repair an
unrelated complete marker or authorize a changed database.

## Restore safely

First freeze admissions and retain current state for diagnosis. Initial supported
restore is within the same local owner-lock lineage: preserve the original lock's
device and inode, directory ownership and protected selection history. The native
lineage row and backup identity bind both values; an accidentally equal inode on
another filesystem cannot authorize restoration. A fresh directory or lock is a
different lineage and is refused. Moving controller authority to another host
needs its own separately authorized procedure.

For selected maintenance, root first runs `freeze --kind backup|restore|downgrade`
with a fresh `--transition-id`, the original `--cutover-proposal`, a new
`--final-backup`, `--service-proposal` and `--workspace`. Restore additionally needs
`--restore-backup`, a new `--current-backup`, `--release-backup` and
`--release-proposal`; downgrade needs `--history-export`. The retained root proposal
prints the exact approved paths. A stopped server's persisted `running` or
`draining` mode does not prove liveness: only fresh stopped-owner proof plus the
closed external barrier permits service CAS to paused, preserving all jobs,
bindings, attempts, outcomes, execution identity and claim high-water.

The service runs `backup`, `downgrade-export` or `restore` with that exact
`--root-proposal` and a new `--workspace`; `restore` also takes a new
`--restore-workspace`. Root uses `publish` with the matching service proposal after
fresh independent verification. A backup publishes the same selected authority;
downgrade publication retains a closed barrier and does not grant an old binary
permission to run. Restore publication remains `restore_hold` until the supported
reconciliation release below.

When `backup` or `downgrade-export` stopped after sealing its complete final image
but before the service proposal, repeat that same phase with the exact root
proposal and a new workspace. The tool independently verifies the retained image,
current whole native graph and protected closed barrier before reusing the same
backup identity. It adds no duplicate native transitions. A downgrade also requires
the identical private history index. A partial image, changed graph or mismatched
export stays held with all original evidence preserved. The history JSON is an
evidence index; the complete downgrade handoff also includes the verified whole
database image, protected original sources and external selection/proposals.

The forward migration pins the already-held original lock in the same transaction
as the lineage schema. An existing database with saved configuration, jobs or an
import ledger requires a fresh maintenance guard for that migration. A derived-only
stage1 database retains ordinary automatic upgrade under its exclusive local owner.
An already migrated image with missing or mismatched lineage fails closed.

Close the external selector before replacing database state. Validate the backup's
image, all schema checksums, stable identities and exact protected bootstrap.
Preserve the original database and sidecars before selecting the complete image.
Restore issues a new execution identity while preserving the monotonically
increasing claim epoch. Execution remains paused; all restored nonterminal jobs
receive reconciliation holds, including queued jobs with no attempt in the backup.
A job may have executed after that backup was taken.

An empty restored queue does not prove that no later work existed. A backup can
omit newer jobs, permanent submission bindings, Library versions, audit history or
schedule decisions entirely. Before releasing admissions or execution, preserve
and verify the complete newer authoritative graph and prove that it is retained
or reconciled. Missing or corrupt current evidence and unmerged newer owned state
keep a global hold. Do not let a lost old key become a fresh submission or present
an older Library version as a safely reconciled edit. Keep the claim high-water
mark from all verified current and backup evidence; unknown history grants no resume.
Until the complete newer authority is preserved, current Library and job-list
reads are unavailable. Exact known original evidence may remain observable;
missing job/key history returns the held-authority error rather than an ordinary
absence that could encourage resubmission.

Prove prior publishers and descendants stopped or effectively fenced using fresh
deployment/cohort evidence outside the restored database. Reconcile exact target
UUIDs, references, manifests and publication checkpoints under archive exclusion.
Test and distinguish a database older than archive effects, an archive older than
the database, a missing target and a surviving old worker. Preserve uncertainty and
scoped holds when evidence cannot establish an outcome. An aggregate reconciliation
is distinct from a missing original domain result; never invent one. No restore
enables imported schedules or supplies protected host qualification.

The supported automatic release is deliberately narrow: the verified backup and
fresh pre-replacement image must preserve the same complete owned graph, and every
restored nonterminal job must still be queued with no recorded attempt. Fresh
artifact review and stopped-owner qualification must also pass. Recorded attempts,
missing current evidence or newer unmerged keys/versions/history retain their
holds. The tool preserves those images and diagnostics; it does not merge graphs,
recover an unrecorded original result or mark uncertain work successful. Use a
separately reviewed forward repair or reconciliation procedure for those cases.

The service's `reconcile --root-proposal EXACT_PROPOSAL --restore-id EXACT_ID
--workspace NEW_DIRECTORY` appends the actual current review under fresh fencing.
If eligible, it seals the approved release backup/proposal; root `publish` verifies
and publishes that exact release. A reconciliation observation alone grants no
resume. Retain both restore/current images and the original proposal even after a
successful release. No command enables calendars.

Native restore retains each relevant target pin through artifact review,
SQL reconciliation and final revalidation. The live transition keeps the
original archive flock throughout. The review and final rechecks enter
separate scopes of the same borrowed loan. The review scope exits before
waiting for the SQLite commit so the commit thread can validate the transition.

## Downgrade through reconciliation

After database-owned edits or jobs exist, selecting an old binary and stale TOML
would discard owned intent or revive old work. Freeze admissions and execution,
retain both stores and exact original history, export the complete owned state,
and reconcile all outstanding jobs and external effects. A current Library export
alone omits versions, tombstones, audits, jobs and permanent bindings.

Require an explicit reviewed operator handoff and compatible target format before
any downgrade. Unsupported or unresolved state keeps the barrier closed; prefer
forward repair. There is no automatic rollback, deletion of unknown state or
reactivation of old schedules. See [archive recovery](recovery.md),
[database operations](database-operations.md) and
[deployment rollback](deployment-centos-stream-10.md#rollback-compatibility).

## Selected schema upgrade contract

A stock release change can preserve the selected schema and marker while
the indexed database has accumulated committed observations. Follow the
[stopped selected stock upgrade](containers.md#stopped-selected-stock-upgrade).
The root maintenance reader captures the original main file and committed
WAL under the original SQL owner lock and opens SQLite only on private
copies. The approval binds the current complete logical digest as well as the
original cutover manifest. The release receipt records both backup manifests
and the physical identity of the newly sealed image and manifest.

A newer binary cannot open an older selected authority as an ordinary controller.
The [qualified upgrade design](adr/decision-174.md) uses a private root/service
transition: freeze the original selection with fresh fencing, retain the verified
preimage, migrate only through the service owner, seal the final image, verify the
stopped live replica, then publish the exact new schema identity. Root never writes
live service SQL. Historical image inspection accepts only validated supported
checksum prefixes and grants no mutation/import/startup capability. Every owned
forward migration requires current qualification, including upgrades after the
initial owner-lineage migration.

Preserve original controller/archive/bootstrap, owner-device/inode lineage, native
selection/generation and verification identities. Failure leaves the frozen marker
and both proposals/images for exact inspection, with no automatic rollback or
old-writer fallback. Older binaries refuse new schemas. Ordinary restore retains
its current-schema candidate requirement; inspecting an old backup is not permission
to restore it silently. Use the matched release's private upgrade commands below;
no upgrade route exists in REST, the browser, MCP or a worker message.

### Original authority lock custody

The selected controller borrows the original startup and SQLite owner file
descriptions from its current process. The loans share the exact selection
witness and check the current controller, archive, schema and immutable owner
lineage through the existing `ReadIndex`. The bounded reader closes before
either descriptor can be exported. Returning a loan leaves its original lock
held by the owner.

The owners refuse to close while a loan is active. Detected descriptor loss
or ambiguous close retains the actual owner, holds further SQL admission and
never retries an uncertain descriptor number. An already entered transaction
retains its actual commit or rollback outcome. The loans are a prerequisite for
provider registration, which also requires independent installed service and
artifact qualification. See [provider authority](adr/decision-177.md).

### Upgrade a selected database

Retain the exact predecessor binary, original cutover root proposal, selection
marker and bootstrap. Establish the same protected custody, stopped cohorts and
original interlocks described above. The new schema appends storage authority
without reading, initializing or moving an archive. A dry run returns an intent
digest and grants no authority; it is not a substitute for the live guard.

The supported predecessor's legacy target registry contains only the original
`default` target and its expected UUID. Additional legacy target IDs stop storage
adoption transactionally, including disabled or unselected ones. Preserve their
rows, publication evidence and the complete preimage for explicitly reviewed
reconciliation; their absence from the shipped single-target workflow does not
prove there are no physical copies. Do not delete those records to make migration
pass. Unselected generations of the original target are normal retained history
and are preserved without being inferred as current actual placements.

Run the first phase as root. Use fresh absolute, disjoint output paths whose
parents already have the required root/service custody:

```sh
python -m hfcache.database_admin --server-config /etc/hfcache/server.toml \
  upgrade-freeze --transition-id 0123456789abcdef0123456789abcdef \
  --cutover-proposal /protected/transitions/original-cutover.proposal.json \
  --preimage /protected/transitions/upgrade-preimage \
  --final-backup /var/lib/hfcache-transitions/upgrade-final \
  --service-proposal /var/lib/hfcache-transitions/upgrade-service.json \
  --workspace /protected/transitions/upgrade-inspection
```

Record the exact `root_proposal` path returned by this command. It retains a
complete verified preimage before publishing the frozen marker. Run the service
phase as the configured service UID, substituting that exact returned path:

```sh
python -m hfcache.database_admin --server-config /etc/hfcache/server.toml \
  upgrade-prepare --root-proposal /protected/transitions/exact-upgrade.proposal.json \
  --workspace /var/lib/hfcache-transitions/upgrade-inspection \
  --verify-workspace /var/lib/hfcache-transitions/upgrade-final-inspection
```

The service validates the retained graph, migrates under its original SQL owner,
seals a complete final backup and closes the owner before independent final
inspection. Run publication as root with that same root proposal and the exact
service proposal declared by it:

```sh
python -m hfcache.database_admin --server-config /etc/hfcache/server.toml \
  upgrade-publish --root-proposal /protected/transitions/exact-upgrade.proposal.json \
  --proposal /var/lib/hfcache-transitions/upgrade-service.json \
  --workspace /protected/transitions/upgrade-final-inspection
```

On interruption, preserve all artifacts and the closed selector. If root retained
its proposal before the freeze marker was published, root may finish that exact
intent with `upgrade-repair-freeze --root-proposal EXACT --workspace NEW_ROOT_PATH`.
An interrupted service step can repeat `upgrade-prepare` with the same proposal
and fresh inspection paths; committed supported intermediate migrations are
verified before applying the remaining suffix. A complete retained final image
must still match the freshly stopped live graph. Changed bytes, missing evidence,
failed qualification or an unrelated proposal keep the transition held. There is
no automatic rollback or old-writer fallback. Publication changes only the schema
selection identity and does not activate schedules or deploy/start services.

## Repository-scoped attempt authority

Schema 20 retains the global claim high-water mark and the complete predecessor
graph. Its archive execution mode starts global. A protected handover binds
scoped mode to the selected execution generation and controller incarnation. The original owner pauses or
drains execution, then sets the durable handover hold. This closes new job and
provider admissions and claims while existing queues, acknowledgements and
recovery remain available. Mode changes require the hold, no active or uncertain
attempts, no active or unresolved provider and no restore hold. The owner
releases the hold after verifying custody, then resumes execution. Process and flock custody must also be established by the
selected controller. Loss of its original incarnation or restoration of another
execution generation closes dispatch and leaves old grants inert. The protected
replacement may first return to global mode after verifying a complete drain and
original custody. A subsequent scoped transition requires fresh qualification.

For a commissioned operator request, the same singleton also stores a SHA-256
digest identifying the exact accepted delivery. The owner reserves it while
draining, in the transaction that sets the hold. The digest continues to block
job and provider admissions, claims and running dispatch after the mode change
releases the physical handover hold. Only the matching durable completion can
retire that digest while dispatch remains paused or draining. Backup and restore
retain the digest with the selected graph. An outstanding digest requires its
original approval and receipts for reconciliation after process or path changes.

Only an explicitly granted single-repository, target-qualified Sync or pinned
revision Verify may share execution. Its permanent grant seals the attempt,
job, controller and worker incarnations, generation, epoch, target, archive,
storage specification, repository and original item. Distinct grants require
distinct original workers and disjoint target/repository pairs. A stopped or
terminal attempt retains evidence but cannot admit fresh messages. An
uncertain attempt retains its exclusion through fenced reconciliation. For
an active grant a fresh message must match that exact sealed grant even after
an independent claim advances the high-water mark. Every new scoped claim,
including the first, requires a grant. Predecessor attempts retain global
exclusion and exact current-epoch validation. Legacy or wider execution
requires a drained handover back to global mode.

## Scoped capacity and scheduling

Schema 21 records a physical reservation with every v4 scoped attempt seal.
A new v3 preparation receives an explicit control-only marker. The physical
lane and active v3 preparations exclude each other. The attempt's frozen
storage scope supplies its target and protected capacity-domain identity.
A global monotone revision fences live observations across all domains.
The controller reads that revision before probing the admitted target and
supplies the stricter observed free space and safety floor to the writer.
Any intervening allocation, resize or release requires a fresh observation.
The writer subtracts other remaining obligations in the shared domain before
granting bytes. A target with unknown independence must run alone. A change
of domain name on an occupied target requires a drain. Aggregate workflow,
transfer and hash slots stay charged through uncertainty.

Schema 22 accepts the additional `publication_enrollment` field for an
enrolled transfer. The issuer matches the digest against the authenticated
slot and ticket before inserting the original proposal. The allocation and
its complete proposal commit in the same transaction as the attempt seal.
The original proposal remains available to stopped-attempt inspection.

The database stores remaining physical bytes independently of its own metadata
budget. An original attempt can resize its obligation with a fresh live sample
and its current revision. Shrinking requires verified physical progress or a
safe discard. Replays use the same attempt, expected revision and request.
Only the current protected reconciler can release bytes or slots. It proves
the original effect-slot and descendant shutdown, reconciles the target and
records its recovery ID, plan digest, effect-stop digest and every confirmed
parent and child phase challenge. An ordinary worker outcome, joined result
or prepared receipt retains the debt. Unresolved predecessor attempts without
measured bytes hold admission. Physical debt blocks a global handback and
provider execution even after the job has left its active state.
Backup, restore and restart preserve every obligation and its original scope.
Restoration and a new controller incarnation confer no resize authority.

Each worker role first rotates eligible targets, then repositories within its
target. Within a repository, the oldest unvisited job receives the next turn.
Inspecting a job advances its durable turn, including provisionally offering
it to a planner. Subsequent bounded pulls reach work beyond the first page. Queue observations consume
no workflow or producer slots. A feasible older job waiting on incumbent
obligations may drain its pool after four later same-pool admissions. A full
planning cohort or a stale capacity sample preserves its last measured demand
and bypass count. A fresh changed estimate or infeasible solo demand resets
that priority. A job
that exceeds its live solo capacity receives no bypass protection. Other
domains continue.
Queue reasons change independently of transfer telemetry.
