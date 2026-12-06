# hfcache Architecture

| Field | Value |
| --- | --- |
| Status | Normative contract for implementation |
| Schema baseline | All durable formats begin at `schema_version = 1` |

This document is the architectural contract the implementation is written
against. Where it uses **must**, **must not**, **never**, and **only**, the
statement is a testable requirement; each such requirement carries a stable
identifier (`AD-nn`, `NG-nn`, `FS-nn`, `TX-nn`, `FW-nn`) that source comments,
tests, and review notes cite directly.

Companion contracts: `docs/configuration.md` (configuration schema),
`docs/schemas.md` (durable JSON schemas), `docs/cli.md` (command surface, JSON
output, exit codes), `docs/security.md` (threat model and controls).

The [invariant register](invariants.md) collects current cross-contract
constraints. [Architectural decisions](adr/README.md) retain rationale,
alternatives and amendments; this document owns the detailed architecture.

## 1. Mission

`hfcache` archives **complete revisions of Hugging Face model and dataset
repositories** at resolved immutable commit SHAs onto long-term TrueNAS storage,
and publishes them as immutable ordinary-file trees that downstream systems copy
over a server-enforced read-only NFS export. Public repositories work anonymously;
private and gated repositories require the explicit authenticated scope in
`AD-21`.

The unit of value is a **repository-complete revision**: every file present in
the upstream repository at one resolved commit SHA, locally SHA-256 verified,
described by a durable manifest, and reachable through an atomically replaced
reference. A revision is either completely published and verifiable, or it is not
visible to consumers at all. There is no partial state in between.

## 2. System context

```mermaid
flowchart LR
    T["systemd timers<br/>sync · verify"] --> W["Writer VM<br/>hfcachewriter.lab.example.com<br/>CentOS Stream 10"]
    W -->|"HTTPS, huggingface_hub"| H["Hugging Face Hub"]
    W -->|"NFSv4.2 read/write<br/>exact-host export"| N["TrueNAS dataset<br/>tank/huggingface-archive"]
    C["Downstream consumers"] -->|"NFSv4.2 read-only<br/>published/ export"| N
```

Exactly one host mutates the archive. The writer resolves a configured reference
to an immutable commit SHA, downloads the complete snapshot into a private Hub
cache that lives on the archive dataset, hashes newly introduced content,
publishes an immutable tree by hardlinking cache blobs into a staging directory
and atomically renaming it into place, and then atomically replaces the reference
consumers read.

Consumers mount only the `published/` subtree, read one small JSON reference,
copy the exact immutable tree it names, and verify the copy against the manifest
it names. Consumers never point `HF_HOME` or `HF_HUB_CACHE` at the archive and
never depend on the Hugging Face cache symlink layout.

### 2.1 Trust and authority boundaries

| Boundary | Authority | Enforcement |
| --- | --- | --- |
| Hub → writer | Untrusted content, trusted transport | TLS verification always on; repository content is never executed, imported, or unpickled |
| Writer → archive | Sole mutating authority | TrueNAS export restricted to the writer's exact `/32`, Mapall to `hfcache-sync:hfcache-archive` |
| Archive → consumers | Read-only | Server-side read-only export of `published/`, Mapall to `hfcache-read:hfcache-archive` |
| Operator → writer | Configuration and lifecycle | Root-owned configuration and unit files; unprivileged service identity |

A downstream consumer is not trusted to be well-behaved, but is also not able to
damage the archive: read-only enforcement is server-side, not advisory.
Every principal allowed onto that consumer export is nevertheless inside the
repository-content authorization boundary: the archive has one publication tree,
not per-repository ACLs, so a consumer allowed to read it must be authorized to
receive every configured public, private, and gated repository.

### 2.2 Transport-neutral services

`services/context.py` carries immutable execution/result records, independent
of transport frameworks. `services/queries.py` owns local metadata orchestration
for version, configuration-validation payloads, initialization inspection,
status, inventory, verification estimates, and identity-based existing evidence
reads. `services/commands.py` owns typed command orchestration: credential
resolution for Hub commands, selection, guards, reconciliation, invocation of
existing domain algorithms, classified results and exact durable run identity.
The CLI keeps argument parsing, bootstrap configuration loading and rendering.
The narrow metadata interface exposes no commands, Hub client, credential
resolver, or writable helper. Future transports must reuse
these services rather than invoke CLI callbacks (decision 108, INV-012).

Status includes configured repositories in configuration order, followed by
unmanaged published repositories in canonical identity order. Explicit selectors
restrict that union; a repository absent from both is HFARG004. Inventory comes
from references/manifests, independently of the derived repository catalog.
Verification confidence is keyed by exact publication instance (decision 62).
Metadata queries take no archive lock and do not rebuild state. Consumers must
handle a publication disappearing between separate reads, as required by FS-12.

Public command services acquire the common archive lock once; adapters and
operation runners must not wrap them in a second acquisition. Domain
helpers invoked inside that ownership do not acquire service locks. Sync keeps
its download producer joined before the service releases the lock (AD-19).
All non-estimate verification modes hold lock-before-storage-preflight through
target resolution, hashing, report persistence and catalog read/merge/write.
Atomic JSON replacement protects readers, not competing merges (decision 110).
Probe-enabled doctor and confirmed initialization also hold the common lock;
they run their own diagnostic/initialization checks because requiring an existing
valid sentinel before inspecting or creating one would contradict their purpose.
Read-only doctor, initialization inspection/no-confirm, plans and previews take
no archive lock. Verification does not reconcile or contact the Hub.

### 2.3 Typed HTTP command admission

[Decision 116](adr/decision-116.md) exposes explicit strict command routes through
`api/commands.py`; `api/command_models.py` owns transport DTOs independently of
archive/receipt schemas. Sync, installed planning and diagnostics use the same
`CommandServices`; actual verification always delegates to the private executor.
No adapter dispatches the CLI or reconstructs domain algorithms. Selector sets
normalize before idempotency hashing, while execution keeps installed ordering.

Durable keyed 202 admission is distinct from an exact terminal domain Envelope.
Plans/read-only diagnostics still use the bounded lane because they can resolve
installed Hub credentials, contact the Hub and write control-state evidence.
Only installed validation is an immediate query. Candidate hooks remain pure
syntax/authority assessment for API-backed reader CLI; a request cannot redirect an installed
credential to a proposed endpoint or select a server-local configuration path.

AD-01–03/17–19, TX-07 and capacity/verification/failure invariants are unchanged:
complete observed immutable snapshots, pre-Hub reconciliation, whole-run capacity
and continuation policy, joined producer lifetime, exact report identity and
retention authority remain in their existing shared implementations. No durable
shape, runtime dependency, MCP capability or deployed host boundary changes.

### 2.4 Explicit maintenance transport

[Decision 117](adr/decision-117.md) extends typed keyed command admission to
separate maintenance preview/apply resources, exact-manifest repair and guarded
initialization. URL identity determines preview versus apply; a request never
supplies an executable plan or implicit apply default. Every archive-affecting operation requires
a writer and repeats policy/scope/evidence checks inside the service-owned flock.
Reader-authorized previews still persist local receipt/event/result history.
Preview output grants no subsequent mutation authority. Recovery ambiguity,
quarantine batch proof, one-round prune, unmanaged-only purge, canonical cache
APIs, original manifests/audits and prune's commit boundary remain unchanged.

Initialization requires the disabled-by-default server maintenance gate plus
confirmation/restatement of the configured root/UUID. This gate covers
initialization only. Shared initialization uses its own locked mount/known-layout
checks and writes the sentinel last; startup, health, recovery and missing sentinel
never initialize. This exposes existing service authority without adding a new
archive algorithm, durable format, dependency or production action.

### 2.5 Independent synchronous API client

[Decision 118](adr/decision-118.md) adds a base client with separate strict reader
configuration, without archive TOML/mounts, Hub credentials or optional server/MCP
frameworks. Explicit URL/socket overrides replace the configured endpoint group;
only the selected protected API file/named systemd source resolves credentials.
Verified transport rejects redirect/ambient proxy authority and validates strict
wire versions/identity under finite per-response/page/read-retry/poll budgets.

Old operation observations retain admitted UUID/fingerprint and exact domain
Envelope/run identity. Keys exist before POST; uncertainty preserves the original
key/route without automatic replay or cancellation of accepted work. No local
archive fallback or automatic daemon startup exists. The API-backed CLI uses
global reader/candidate mode options and independent operation-observation commands.
This client changes no FS/TX,
durable shape, dependency, publication copy rule or writer authority.

### 2.6 Reader CLI and candidate policy

[Decision 119](adr/decision-119.md) uses the typed client for actual reader modes,
preserving server Envelope IDs/times/status/exit in JSON and classified human
rendering through one terminal result.
Complete page reconstruction and inventory/revision joins enforce finite aggregate
bounds and current-publication consistency; they cannot silently discard rows or
substitute observer metadata. Explicit local validation remains bootstrap, never
fallback. Remote inspection uses the configured writer target; optional root
restatement compares returned authority without accessing a client archive path.

Candidate content is read on the CLI host and syntax-validated independently of
installed compatibility/credentials. Compatible planning rechecks all six authority
fields after queue waiting before using installed Hub policy/credentials, while
previewing candidate repository/policy intent. Valid incompatible proposals stay
valid, and broken installed policy permits unknown-compatibility syntax validation.
The receipt retains installed admitted fingerprint; absent candidate preserves
historical plan key digests and explicit null refuses. HTTPCore 1.0.9 becomes an
explicit base dependency for resource-safe Unix client transport; its locked
package/version is unchanged. No API configuration install,
new durable shape, writer authority or MCP is introduced. CP-11's
privileged host installation/backups and exact candidate/base confirmation remain.

### 2.7 Operational CLI and observation

[Decision 120](adr/decision-120.md) removes the operational CLI's direct mutation
backend. Pure request objects can be shared without importing executors; typed
HTTP leaves credentials, preflight, recovery, flock and private verification with
the writer. JSON stdout preserves the exact terminal server Envelope; human output
summarizes it. Explicit detach
is schema-1 `operation_admission`, not a domain-success Envelope. Show/lookup
preserve server metadata Envelopes and wait preserves the stored command result.

Validated nonsecret key and accepted operation ID appear on stderr even quiet.
One finite observation deadline covers sanitized sequenced events/status/result
reads and retries. Timeout/Ctrl-C/connection loss retain handles and uncertainty;
client departure never cancels or replays accepted work. The optional legacy init
UUID comes only from authenticated inspection while root/confirmation remain
explicit; no-confirm refusal submits nothing. Native activated services and selected rootless worker-created listeners are
separate profiles. Follow the [deployment guide](deployment-centos-stream-10.md)
for profile-specific isolation, NAS and workload validation before use.

### 2.8 Database-owned jobs and typed workers

The database authority components use the existing local ReadIndex write owner
for Library configuration, immutable admission and claimed attempts. The profile
is not yet deployment-selectable. A short FULL-durability claim binds one queued
job to its attempt, logical execution epoch, physical worker and domain run ID.
Global mode counts an uncertain attempt as the active workflow. A protected native
controller can instead admit two independent, target-bound preparation claims.
Each claim retains the original worker and its own repository exclusion through
stopped recovery. No SQL lease spans external I/O. See
[protected handover](archive-ownership.md#protected-control-plane-handover).

Separate authenticated Unix endpoints admit writer Sync/Plan and credential-free
offline revision Verify. Workers receive frozen typed intent and protected
bootstrap, never SQL access or arbitrary executable plans. Resolution is durably
acknowledged before transfer or retained-reference updates. Reports preserve the
actual frozen configuration fingerprint; current Library labels travel separately
as a complete bounded metadata snapshot. Monotonic reports and their exact ACKs
commit together; reconnect resends pending bytes without rerunning a domain step.

Exact per-attempt byte measurements and retained event suffixes support finite
authenticated observation. Snapshots, sequenced SSE and polling copy bounded data
out of short SQL leases before waiting for the network. A gap requires resnapshot;
reconnect never repeats admission. Measured work and connection keepalives cannot
establish integrity, termination or the original outcome. Prefix pruning preserves
immutable attempt/effect evidence and compact terminal authority; result reads
validate the original committed Envelope. See [progress and reconnects](jobs.md#read-progress-and-reconnect).

Controller health proves neither executor availability nor archive integrity.
Restart begins paused and can observe the same active attempt. Lease expiry or
socket loss retains ownership; process-stop proof alone does not reconcile
publication effects. See [jobs](jobs.md#claimed-execution-and-worker-roles),
[worker security](security.md#typed-worker-authority) and
[decision 168](adr/decision-168.md).

### 2.9 Storage target identity and placement

The [target resource contract](storage-targets.md) extends database authority with
stable storage identities and immutable admitted specs. The original archive is
adopted as target `default`, preserving its sentinel, root, bytes and publication
history. Controller identity and its original archive compatibility anchor do not
follow the mutable default. One repository has versioned desired placement and
separate target-qualified actual copies; Save cannot move or delete them.

Each target keeps the complete §5 layout on its own filesystem. Existing `FS-01`
through `FS-04`, `FS-19`, `FS-21` through `FS-23`, `AD-17` and all publication and
consumer rules apply per target. Archive effects on all targets still require
the original global lock. The selected controller holds that lock for its
lifetime in scoped mode and can admit preparations for distinct repositories.
A separate constrained provider realizes approved bindings
outside HTTP workers; the old host helper gains no mount authority. Legacy
single-target protocols remain original-target pinned until explicit versioned
multi-target activation. See decisions [171](adr/decision-171.md) and
[172](adr/decision-172.md).

## 3. Architecture decisions

These decisions govern current contracts. A change requires an explicit
technical decision and compatibility assessment; incompatible versions refuse.
Documented same-version extensions retain their specific rollback barriers.

### AD-01 — The archive unit is a complete snapshot at one resolved commit SHA

**Decision.** Every archived artifact is the full file set of one repository at
one full 40-character commit SHA, resolved before download and used explicitly in
every Hub call.

**Rationale.** A commit SHA is the only identifier the Hub guarantees to be
immutable. Branch and tag names move; downloading by name races against upstream
force-pushes and yields a tree that cannot be described by a stable manifest.

**Consequences.** Reproducible content without Git history. A manifest can state
exactly what a revision contains. Two syncs that resolve the same SHA are
idempotent by construction.

**Rejected.** Mirroring Git history (`NG-01`), which multiplies storage and
complexity for a use case that only ever reads one tree at a time.

### AD-02 — The first sync preserves the latest observed revision; there is no backfill

**Decision.** The first successful sync of a repository publishes the head of the
configured reference at that moment. Commits that occurred before the first
observation are never retrieved.

**Rationale.** The product contract is a rolling archive of what the system
observed, not a historical reconstruction. Backfill would require Git history
(`AD-01`, `NG-01`).

**Consequences.** The archive's oldest revision is the first one observed.
Intermediate commits between scheduled runs are legitimately skipped (`AD-03`).

### AD-03 — Subsequent revisions are whatever each scheduled run observes

**Decision.** Each run resolves the configured reference again. If the SHA is new,
it is published as an additional revision. Commits that appeared and were
superseded between two runs are not recovered.

**Rationale.** The value is having *a* recent complete revision plus recent
history depth, not every commit. Catching every commit would require either
polling far more aggressively or reading Git history.

**Consequences.** Retention depth is measured in observations, not commits.
Operators tune observation frequency through the sync timer.

### AD-04 — Retention defaults to three unique published revisions per repository

**Decision.** Each repository retains at most `storage.maximum_revisions` unique
commit SHAs: three by default, with five supported explicitly. A successfully
published revision beyond that limit prunes the oldest eligible revision. The
current revision is never pruned.

**Rationale.** Bounded, predictable storage with enough depth to roll back a bad
upstream change. Three is the operator-requested default; explicit five-revision
policies remain valid so upgrading does not invalidate existing configuration.

**retention amendment (2026-09-14, decision 102).** The original decision fixed
five in schema version 1. Accepting three and five and defaulting to three is a
deliberate compatibility widening of configuration; no archive JSON format
changes. Rollback to an older binary requires an explicit five-revision policy
(`docs/configuration.md` §4).

**Consequences.** Ordering must be immutable and independent of clocks
(`AD-05`). Pruning is a transaction that can fail without destroying data
(`TX-06`).

### AD-05 — Retention order comes from an immutable publication generation, never from time

**Decision.** Each unique SHA receives a monotonic per-repository integer
`publication_generation` when it is *first* published. Retention ordering uses
only that integer. Wall-clock time, file mtimes, directory mtimes, and upstream
commit timestamps are never used to order revisions.

**Rationale.** Clocks are wrong across restores, replicas, and snapshot rollbacks;
NFS mtimes are not a durable identity signal. An integer assigned once under the
global lock is stable across every recovery path.

**Consequences.** Repairing a SHA preserves its generation and therefore its
retention position (`AD-13`). Crash-induced gaps in the sequence are valid; two
distinct SHAs may never share a generation. Generation allocation reads the union
of retained manifests and pruned-revision records so a prune-then-crash cannot
reissue a value.

Allocation reads the repository's retained publication manifests and the
original manifests and reason records preserved by prune and whole-repository
purge. A returning SHA keeps its first generation and receives a fresh
publication ID. Before allocating, the writer checks that each SHA has one
generation and each generation names one SHA. Incomplete or conflicting
historical evidence holds publication for operator investigation. Current can
still name an older generation after an explicit selection.
[Allocation and compatibility](adr/ad-05.md).

### AD-06 — Upstream disappearance never deletes local content

**Decision.** A `403`, `404`, deleted repository, gated repository, network
failure, or removal of the repository from configuration marks state and reports
it, and deletes nothing.

**Rationale.** The archive exists precisely for the case where upstream is gone.
An availability error is the moment the archive matters most; it must never be
the trigger that empties it.

**Consequences.** Automatic retention follows *successful publication* of a
new revision, never an error path or a configuration edit alone. An explicit
reviewed `prune` may enforce a lowered retention limit (§7.4); permanent removal
of an unmanaged repository requires the separate `purge` workflow (`AD-20`).

### AD-07 — Dependencies are detected statically and warned about, never resolved

**Decision.** Base models, adapters, and similar transitive dependencies are
detected by reading known static metadata only, reported as non-fatal warnings,
and recorded in the manifest. They are never downloaded implicitly.

**Rationale.** Implicit recursive downloads make storage unbounded and turn one
configured repository into an unpredictable dependency graph. Detecting a
dependency by *executing* repository code would violate `AD-15`.

**Consequences.** An undeclared dependency yields warning `HFDEP001`, marks the
repository `completed_with_warnings`, and leaves the exit code at `0` when
nothing else failed. Archiving a dependency is an explicit configuration act.

### AD-08 — Hub access is the official Python client only

**Decision.** All Hub interaction goes through `huggingface_hub` Python APIs
behind a narrow injectable adapter. The application never invokes `hf`, `git`,
`git-lfs`, or `git-xet` as subprocesses.

**Rationale.** Subprocess orchestration converts typed results into scraped text,
hides failures, and couples the archive to CLI output formats. An injectable
adapter also makes the whole ingestion path testable without network access.

**Consequences.** Cache inspection and cache deletion use the supported public
cache APIs; blob paths are never derived by parsing cache directory names
(`FS-10`). Tests use deterministic fakes rather than mocking library internals.

### AD-09 — The native Hub cache on the archive dataset is the canonical download store

**Decision.** `snapshot_download()` writes into `<archive>/.store/hub`, on the
same ZFS dataset as the publication tree. It is private to the writer and is
never exposed to consumers.

**Rationale.** The native cache gives resumable transfers and revision-level
deduplication for free. Putting it on the same dataset is what makes hardlink
publication possible (`AD-11`).

**Consequences.** The cache is operational state, not the archive product. It may
be pruned through supported APIs at any time; the published hardlink trees are
what preserve the bytes.

### AD-10 — Consumers receive an immutable ordinary-file publication tree

**Decision.** Published revisions are ordinary files and directories laid out
with the repository's own relative paths, under a per-publication immutable
directory. Consumers resolve one JSON reference and copy that tree.

**Rationale.** The Hugging Face cache layout is an internal implementation detail
built on symlinks into a blob store. Copying it over NFS is fragile and couples
every consumer to a private format.

**Consequences.** A publication instance directory is immutable once renamed into
place (`FS-05`). Consumers need no Hugging Face software to consume the archive.

### AD-11 — Publication hardlinks within the dataset; copy mode is explicit and never a silent fallback

**Decision.** `publication_mode = "hardlink"` is the default and links cache blobs
into the publication tree. `publication_mode = "copy"` duplicates bytes and must
be selected deliberately after a capacity review. If hardlinks are unavailable
and copy mode was not configured, sync **fails before downloading**.

**Rationale.** Hardlinks give consumers an ordinary-file tree at zero additional
storage. A silent fallback to copying would multiply storage without warning and
could fill the dataset mid-run.

**Consequences.** `doctor` proves hardlink, atomic-rename, and atomic-ref
capability against the real dataset before the capability is relied upon. The
application never `chmod`s a hardlinked file, because that would mutate the
shared cache inode; read access is granted by directory mode and the export.

### AD-12 — Durable archive authority is JSON on the filesystem

**Decision.** Manifests, references, catalog, run reports, verification reports,
and transaction journals are versioned JSON files written atomically. There is no
SQLite or other mutable database on NFS.

**Rationale.** A single-writer archive whose authority is the filesystem can be
recovered by reading the filesystem. Databases on NFS add locking failure modes
and a second source of truth that can disagree with the tree.

**Consequences.** The catalog is *derived*, never authoritative: it can always be
rebuilt from immutable manifests and references. Recovery reads durable evidence
rather than replaying a log of intentions.

**operation control state amendment (2026-10-17, decision 114).** Service-private local operation
receipts/results add an independent versioned JSON control-state family, outside
archive/publication trees. The receipt is admission/key authority; only its
indexes are derived. It never supersedes archive evidence or reconstructs a
command from a journal. The no-database rule remains unchanged; see
[schemas §13](schemas.md#13-service-private-operation-control-state).

**Supplemental metadata amendment (2026-10-19, decision 133).** The optional
`published/metadata/` extension holds independently versioned historical tag
snapshots and derived exact-publication observations. Snapshots preserve only
last-observed configured labels, which are not reconstructible from current
config. They cannot authorize archive membership or integrity. Observations
remain subordinate to retained references/manifests; see [discovery](discovery.md).

**Indexed observation amendment (2026-11-10, decision 167).** A separately
versioned local SQLite projection may serve last-observed metadata. Its file and
sidecars must be on supported local storage outside the archive. One controller
owns writes; isolated bounded collectors read filesystem authority. A validated
replacement generation becomes visible atomically, preserving prior usable rows
on failure. Indexed responses declare observation times, coverage and generation;
they cannot certify current physical existence or authorize commands. Existing
configuration files, JSON operation stores, publication/recovery algorithms and
global archive mutation exclusion remain authoritative. See
[indexed observations](discovery.md#indexed-observations) and
[decision 167](adr/decision-167.md). Legacy live reads retain their fresh-byte
validation rules.

**Product-authority amendment (2026-11-11, decision 168).** The local SQLite
owner additionally stores editable Library intent and durable job control state.
This is separate authority for product configuration/admission, not a replacement
for immutable archive manifests, references or transaction journals. Claims,
resolved SHAs, message ACKs and original results are durable SQL facts; external
effects still require exact filesystem evidence. The database and sidecars remain
outside NFS. Deployment selection requires the migration/restore barriers in the
[job contract](jobs.md#authority-selection-and-preservation); source components
alone do not select it. Legacy operation evidence remains preserved.

**Storage-authority amendment (2026-11-14, decisions173/174).** Stable storage
resources, immutable binding/spec history, desired Library destinations and exact
admitted job scopes are additional local SQL authority. They live beside the
legacy derived target/projection tables and participate in complete authority
backup/restore proofs. Desired placement does not establish an actual copy or
authorize mount effects. Original-target adoption preserves the protected root,
UUID and all archive/publication bytes; unsupported secondary legacy identities
stop migration for explicit reconciliation. Selected schema upgrades retain a
verified preimage and frozen external barrier, use the qualified service SQL
owner for forward migration, and require independent stopped-live verification
before selecting the new schema. See [storage resources](storage-targets.md),
[decision173](adr/decision-173.md) and [decision174](adr/decision-174.md).

### AD-13 — Repair replaces a damaged instance without changing what the revision *is*

**Decision.** `repair` re-downloads the same immutable SHA into an isolated,
transaction-scoped cache, verifies every file against the **original** manifest,
and publishes a new instance under a new publication ID while preserving the
SHA's original `publication_generation`. Expected digests are never rewritten to
match newly observed bytes.

**Rationale.** Corruption must not be able to launder itself into the expected
value. The manifest is the evidence; a repair either reproduces it exactly or
fails loudly.

**Consequences.** A superseded instance stays readable at its original locator for
a seven-day grace period so an in-flight consumer copy can finish. Repair is
verification-gated at both ends: against the original manifest before publication
and against the new tree before any reference moves.

### AD-14 — Every mutation is bounded by an atomic filesystem operation and a durable checkpoint

**Decision.** Sync, publication, prune (including purge), repair, and recovery
advance only through atomic `rename(2)` operations on the same filesystem, each
recorded as an append-only checkpoint in a transaction journal after the
operation is durable.

**Rationale.** Crash safety cannot rest on the process finishing. It must rest on
each intermediate on-disk state being unambiguous and forward-recoverable.

**Consequences.** Every state a crash can leave behind is enumerated (`TX-01`
onward) and has exactly one correct resolution. When state is ambiguous, the
application stops and reports rather than guessing (`AD-16`).

**Supplemental atomic-file exception (2026-10-19, decision 133).** Approved
metadata adjuncts and their directory creation alone use independently atomic,
idempotent updates under the common lock, initialized-archive/storage preflight
and unfinished-journal guards. No new journal or cross-file atomicity is promised.
This does not change existing transaction algorithms or verification catalogs.

### AD-15 — Repository content is data, never code

**Decision.** The application never executes, imports, unpickles, or instantiates
repository content, never sets `trust_remote_code`, and never follows a path that
resolves outside its approved roots.

**Rationale.** The archive ingests arbitrary third-party content from a public
Hub. Treating any of it as executable would make the writer's storage authority
reachable by whoever last pushed to an upstream repository.

**Consequences.** Dependency detection is limited to parsing known static
metadata (`AD-07`). Repository paths are validated for containment, spelling, and
regular-file type before any link or copy.

### AD-16 — Ambiguity stops the machine; it never triggers a guess

**Decision.** Unknown files, unknown journal schema versions, impossible
checkpoint combinations, inconsistent manifests, and ambiguous reference state
are reported and preserved. They are never deleted, rewritten, or resolved by
heuristic.

**Rationale.** Every automatic guess in a storage system is a potential silent
data loss. An operator reading a precise report loses minutes; an incorrect
automatic repair can lose a revision permanently.

**Consequences.** Recovery is roll-forward oriented and idempotent. When two
resolutions are both defensible, the application prefers over-retention to
deletion.

### AD-17 — One writer; locking is local

**Decision.** Exactly one host has read/write access, enforced by the export's
exact-host restriction. Mutual exclusion between `sync`, `verify`, `prune`,
`purge`, `repair`, `recover`, quarantine apply, probing `doctor`, and confirmed
initialization is a local exclusive lock under `/run/hfcache`. All non-estimate
verification modes hold it from target resolution through report/catalog
persistence; the storage preflight runs after acquisition (decision 110). The
scoped native path in decision 184 is the exception: it keeps verification
hashing outside the target commit range and holds that range only for the
version-checked report/catalog write.

**Rationale.** With a single writer, local locking is sufficient and correct.
Distributed locking over NFS is a well-known source of subtle failure and buys
nothing here.

**Consequences.** No leader election, no distributed coordination, no lock files
on NFS. A second writer host is a design change, not a configuration change.

The [archive ownership inventory](archive-ownership.md) traces the actual
command phases and target-wide state behind this lock. [Decision 184](adr/decision-184.md)
specifies the prerequisites for narrowing it within a single host.

### AD-18 — Ingestion verification hashes bytes; it does not trust identifiers

**Decision.** Every newly introduced unique physical object is read and SHA-256
hashed locally before publication. A previously computed digest is reused only
when the object is proven to be the same physical inode as an already-verified
retained publication with the same size.

Within the same ingestion operation, the digest just computed may be carried
through hardlink staging without reading the bytes a second time only when the
source still has the exact `(device, inode, size)` identity observed by that
hash and the staged destination is proven to be that same object. This is not
cross-run digest reuse: the manifest still records `hashed = true`, because the
operation read the bytes itself.

**Rationale.** A cache path, an mtime, a prior-run inode number, an upstream Git
SHA-1, or an opaque Xet identifier describes *provenance*, not the bytes
currently on disk. Only reading the bytes proves the bytes.

**Consequences.** Upstream-supplied digests are recorded as additional comparison
values, never as substitutes. A hash or completeness failure prevents
publication; it never becomes the new expected value. Hardlink publication
proves object identity rather than re-hashing an inode whose bytes this same
operation already read; copy publication still hashes the distinct landed
object and compares it with the first-pass digest.

### AD-19 — Download ahead with one bounded producer

**Decision.** When repository-error continuation is enabled, resolve and
estimate the selected queue before transferring bytes, admit its aggregate
capacity requirement, and use one background repository-download producer while
the main thread hashes and publishes completed snapshots in configuration order.
The producer passes the existing `sync.max_workers` budget into its one active
Hub transfer. It is drained before the whole-run archive lock is released.
Strict stop-on-error runs remain fully serial.

**Rationale.** Local SHA-256 reads can occupy the NFS path for many hours while
leaving WAN bandwidth idle. One producer overlaps those independent resources
without multiplying Xet's internal concurrency or creating a second archive
writer. Planning and aggregate admission before the first transfer prevent a
queue from knowingly exceeding the configured reserve.

**Consequences.** Multiple ordinary publication transactions may wait at
`download_completed`; existing per-transaction recovery handles them
independently and the canonical Hub cache remains resumable. Publication,
retention generations, results, and final errors stay deterministic in
configuration order. No worker may outlive the archive lock. Running several
repository transfers concurrently is a separate resource-model change and is
not implied by `max_workers`. The common flock protects the canonical cache.
Queue-ahead retention waits until the producer joins and every downloaded
snapshot has been consumed. Copy-mode publication also rechecks
capacity and holds the allocation guard while writing, so its distinct-inode
copy cannot race a download for space; hardlink staging needs no such pause.
On an unexpected foreground exception, work that has not started is cancelled
and the sole active transfer is joined before the exception releases the lock;
the command never drains the untouched remainder merely because it is stopping.
Each synchronous or prefetched transfer starts with a fresh context. It
receives the run/request/operation correlation plus a grant for one target,
repository, SHA and publication transaction. The grant covers read-only native
target revalidation and journal/staging effects. The foreground owner
retains the flock and performs reference publication, catalog writes and
maintenance. Sync creates a separate Hub adapter for each preparation.
Ingestion and verification hash work runs synchronously in a read-only scope.
It returns evidence to the owning command, which commits and records results.
The run's own allocation guard coordinates the two allocators in prefetch.
[Archive effect ownership](archive-ownership.md).

### AD-20 — Repository removal is explicit, unmanaged, and transactional

**Decision.** Configuration removal and upstream disappearance still preserve
every local byte (`AD-06`). Permanent removal is a separate operator command,
`purge`, which accepts only repositories already absent from configuration and
requires exactly one of `--dry-run` or `--apply`. A broad invocation must say
`--all-unmanaged`; an empty argument list never means all.

**Rationale.** Long-lived archives need an intentional way to release content
whose retention is no longer wanted, but making configuration edits destructive
would turn a typo, partial deployment, or upstream failure into data loss. The
separate command makes deletion visible, reviewable, and journalled.

**Consequences.** Purge validates the complete shallow repository layout against
retained references and immutable manifests before mutation. Any unexpected
entry refuses the whole repository (`HFRET001`, `FS-19`). Cache revisions are
removed only through `huggingface_hub`; references and revision trees are
tombstoned before manifests; the existing prune commit point and recovery rule
apply. Original manifests and one reason record per removed revision remain in
`audit/pruned/`. Audit metadata is not archive content and is never purged.

### AD-21 — Restricted Hub scope is explicit and shares one consumer boundary

**Decision.** `hub.token_mode = "required"` is the sole opt-in for private and
gated repositories. It must resolve an explicit `--token-file` or systemd
credential before any Hub request; that credential is passed to every Hub call.
`disabled` and `optional` remain public-only even when `optional` finds a token,
so installing a credential cannot silently widen repository scope. Restricted
content is published through the same immutable ordinary-file tree as public
content, and every consumer of that tree must be inside the same authorization
boundary as the credential owner.

**Rationale.** The deployment is a private network with one internal consumer
boundary. Within that boundary, refusing bytes the configured service account is
authorized to retrieve prevents the archive from serving its actual mission.
The mode must still be explicit: a token installed for identity checks or rate
limits is not consent to retain and redistribute every repository it can see.

**Consequences.** A missing required credential is `HFARG008` at exit `10`.
`HFHUB006` remains the public-scope refusal for `disabled` and `optional`; under
`required`, a gate the credential has not accepted is an access failure
(`HFHUB005`). Hub revocation or repository removal stops future resolution but
never deletes an already published revision (`AD-06`); an operator who must
remove retained restricted content removes the repository from configuration and
uses the explicit `purge --dry-run` / `purge --apply` workflow (`AD-20`). No
durable JSON shape changes: access scope is configuration intent already covered
by the configuration fingerprint.

**Rejected.** Allowing restricted content whenever `optional` happens to find a
token, because deployment state would change archive scope. Per-repository
credentials or publication ACLs, because this deployment has one internal
consumer boundary and those mechanisms would claim isolation the export does not
provide. Automatic deletion on access revocation, because upstream state is not
authority to destroy local archive data (`AD-06`, `FS-19`).

## 4. Non-goals

These are deliberately out of scope for version 1. Each is a bounded decision
with a stated reason, not an oversight.

| ID | Non-goal | Reason |
| --- | --- | --- |
| `NG-01` | Git history, all branches, all tags, PRs, discussions, issues | The archive unit is one resolved tree (`AD-01`) |
| `NG-02` | Backfilling commits between observations | Follows from `AD-02`/`AD-03`; would require `NG-01` |
| `NG-03` | Materializing dataset payloads hosted outside the Hub repository | Not part of repository completeness; unbounded and unverifiable |
| `NG-04` | Guaranteeing a runnable software environment, dependency set, or image | Different product; the archive stores repository content |
| `NG-05` | Automatic download of base models, adapters, tokenizers, or other transitive dependencies | `AD-07` |
| `NG-06` | Gated or private repositories (retired) | Superseded by `AD-21`; retained here as the historical scope identifier |
| `NG-07` | Spaces, Storage Buckets, arbitrary Git repositories | Different resolution, layout, and completeness semantics |
| `NG-08` | Serving models to inference engines | The archive is storage, not a runtime |
| `NG-09` | Running models, importing modules, unpickling, `trust_remote_code` | `AD-15` |
| `NG-10` | Multiple concurrent writers or distributed leader election | `AD-17` |
| `NG-11` | Running on the TrueNAS host operating system | Storage appliances are not application hosts; the writer is a dedicated VM |
| `NG-12` | A workflow engine, state-machine framework, or Pydantic AI in version 1 | `FW-01` |

Non-goals are not permanent bans. `NG-06` was retired by `Hub access`
(2026-08-23, decision 98) without a durable-schema redesign: the existing
`token_mode`, `credential_name`, and `expected_account` configuration supports
the explicit restricted scope in `AD-21`. `disabled` and `optional` remain
public-only. This paragraph was reconciled with that amendment at `documentation maintenance`
(2026-10-17, decision 106).

*Amended 2026-08-23 at `Hub access` (`AD-21`).* That expected extension is now
implemented: `required` enables authenticated private/gated scope, while the
other modes retain the original public-only behavior. `NG-06` is retired.

## 5. Filesystem layout

One dedicated ZFS dataset holds cache blobs, staging directories, hardlinked
publications, manifests, and atomic renames, so every atomic operation stays
within a single filesystem.

### 5.1 Archive tree

```text
/srv/hfcache/                                    0750  root of the archive dataset
├── .hfcache-root                                0640  sentinel: archive identity
├── .store/                                      0700  private to the writer
│   ├── hub/                                           canonical huggingface_hub cache
│   │   ├── models--<org>--<repo>/
│   │   └── datasets--<org>--<repo>/
│   ├── health/                                        preflight probe area
│   │   └── probe-<probe-id>/
│   ├── quarantine/                                    preserved evidence, operator-released
│   │   └── <transaction-id>/
│   ├── repair/                                        transaction-scoped isolated caches
│   │   └── <transaction-id>/hub/
│   ├── staging/                                       publication trees under construction
│   │   └── <transaction-id>/
│   │       ├── tree/
│   │       └── manifest.json
│   ├── transactions/                                  durable journals
│   │   └── <transaction-id>.json
│   └── trash/                                         prune tombstones, pre-cleanup
│       └── <transaction-id>/
│           ├── tree/
│           └── manifest.json
├── published/                                   2750  the only consumer-visible subtree
│   ├── repos/
│   │   ├── models/<org>/<repo>/
│   │   │   ├── refs/
│   │   │   │   ├── current.json                       which revision consumers should take
│   │   │   │   └── revisions/<sha>.json               active instance for each retained SHA
│   │   │   └── revisions/<sha>/<publication-id>/      immutable repository tree
│   │   └── datasets/<org>/<repo>/                     identical shape
│   ├── manifests/
│   │   ├── models/<org>/<repo>/<sha>/<publication-id>.json
│   │   └── datasets/<org>/<repo>/<sha>/<publication-id>.json
│   └── catalog/
│       ├── repositories.json                          derived index of retained state
│       └── verification.json                          derived archive health summary
├── audit/                                       0700  provenance that outlives the data
│   ├── pruned/<type>/<org>/<repo>/<sha>/
│   │   ├── <publication-id>.manifest.json             byte-for-byte original manifest
│   │   └── <publication-id>.prune.json                why, when, and under which transaction
│   └── repairs/<type>/<org>/<repo>/<sha>/
│       ├── <publication-id>.manifest.json             retired instance's original manifest
│       └── <publication-id>.retirement.json           repair provenance and grace expiry
└── runs/                                        0700
    └── <YYYYMMDD>T<HHMMSS>Z-<run-id>.json             one report per invocation
```

An initialized archive may optionally contain `published/metadata/tags/` and
`published/metadata/observations/` with paths specified in [discovery](discovery.md).
This named supplemental extension is writer-created after normal preflight; old
archives without it remain valid. Unknown siblings are still refused. The
sentinel and initial required layout are never recreated or rewritten.

Layout inspection recognizes the optional `models/` and `datasets/` directories
under `published/repos/` and `published/manifests/` after initialization. It
checks those directory entries without descending into publication content;
publication integrity is checked by verification. Unknown siblings and symlinks
at the inspected layout boundaries remain refusals. These optional namespaces
do not enlarge the directory skeleton created by initialization.

Writer-local paths, none of which hold archive content:

```text
/opt/hfcache/                  root-owned releases and locked virtual environments
/etc/hfcache/config.toml       root-owned, service-readable configuration
/srv/hfcache/                  the NFS mount point (root-owned when unmounted)
/var/cache/hfcache/xet/        disposable hf_xet transfer cache
/var/lib/hfcache/              local operational state, including HF_HOME
/run/hfcache/                  process locks and transient run state
```

### 5.2 Ownership and modes

Modes below are what the writer creates with `UMask=0027` against a dataset whose
root and `published/` are pre-owned by the NAS-side identity.

| Path | Owner:group | Mode | Reason |
| --- | --- | --- | --- |
| Archive root | `hfcache-sync:hfcache-archive` | `0750` | Writer-only; the read identity enters through `published/` |
| `.hfcache-root` | mapped writer identity | `0640` | Readable to the group, writable only by the writer |
| `.store`, `audit`, `runs` | mapped writer identity | `0700` | Cache, journals, staging, provenance, and reports are not consumer data |
| `published` | `hfcache-sync:hfcache-archive` | `2750` setgid | Group-traversable for the read identity; setgid keeps the group on everything created beneath |
| Directories under `published` | mapped writer identity | `2750` | Inherited setgid plus `UMask=0027` |
| Files under `published` | mapped writer identity | `0640` | `UMask=0027`; read access for the export identity, no write |

Published **files** are never `chmod`ed by the application. In hardlink mode a
published file and its cache blob are the same inode, so changing the mode of one
changes both (`AD-11`). Read-only for consumers is enforced by the server-side
export, not by file mode.

A published tree's **root directory** is the exception, and it has to be. "Inherited
setgid" above is true of the directories *under* a published tree and false of the
tree itself: that root is created in `.store/staging/<txn>/`, which is `0700` and
has no setgid to inherit, and it reaches `published/` by a rename — which does not
change a mode. So the only moment its mode can be set is at creation, and
`publication.create_staging` sets it with `mkdir` **followed by an explicit
`chmod`**. The `chmod` is not redundant with `mkdir`'s mode argument: POSIX does
not guarantee `mkdir` honours setgid there, and this NFSv4 server does not — `mkdir`
alone yields `0750`, `mkdir`+`chmod` yields `2750` (the deployment/security contract decision 66).
Removing it would drop the group the read identity depends on, silently, and the
failure would appear on a consumer host rather than this one.

Because the writer export maps every client identity to
`hfcache-sync:hfcache-archive`, files on the mount appear owned by NAS-side ids
with no local account on the writer. Writability is therefore proven by a real
create/fsync/rename/delete probe under `.store/health/`, never by comparing the
local service uid against `st_uid`.

### 5.3 Path grammar

| Element | Grammar | Notes |
| --- | --- | --- |
| `<type>` | `models` \| `datasets` | Plural on disk; the configuration and API use the singular `model` \| `dataset` |
| `<org>` | Hub namespace segment | Preserved exactly, including case |
| `<repo>` | Hub repository-name segment | Preserved exactly, including case |
| `<sha>` | `[0-9a-f]{40}` | The full resolved commit SHA, lowercase; abbreviations are never written to disk |
| `<publication-id>` | `[0-9a-f]{32}` | Random UUID4 hex; opaque and carries no ordering |
| `<transaction-id>` | `[0-9a-f]{32}` | Random UUID4 hex |
| `<run-id>` | `[0-9a-f]{32}` | Random UUID4 hex |
| `<probe-id>` | `[0-9a-f]{16}` | Random hex, unique per preflight |

A repository identifier is exactly two segments, `<org>/<repo>`. Single-segment
canonical identifiers are rejected with a configuration error; every canonical
Hub repository now has a namespaced form (`gpt2` → `openai-community/gpt2`) and
requiring it keeps the on-disk layout unambiguous.

Both segments must match `[A-Za-z0-9][A-Za-z0-9._-]*`, must not be `.` or `..`,
and must not exceed 96 characters. This is validated at configuration load, before
any network or filesystem access.

Ordering within any generated JSON array of repositories, files, or revisions is
deterministic: byte-wise ascending on the relative POSIX path or on
`(type, id, generation)` as applicable. Two runs over identical state produce
byte-identical output. Byte-wise on `(type, id)` is not the same as ordering by
`(type, namespace, name)` — `-` sorts before `/`, so `a-b/x` precedes `a/b-x` —
and the whole identifier is what orders.

#### Repository-relative file paths

The paths *inside* a repository come from upstream and are hostile input
(`docs/security.md` T-02). Each is validated before anything is linked, copied,
or written at it:

| Rule | Reason |
| --- | --- |
| Non-empty, no leading `/` | An absolute path is not a location in this tree |
| No `.`, `..`, or empty component | Traversal, and `a//b` naming the same file as `a/b` |
| No trailing `/` | A file entry that names a directory |
| No C0 control character, DEL, or NUL | Unrepresentable, and a log-injection vector |
| No backslash | A path separator on a consumer platform, where `a\..\..\b` traverses |
| Component at most 255 bytes | `NAME_MAX` |
| Whole path at most 1024 bytes | Keeps every derived absolute path far inside `PATH_MAX` |

The line is drawn at what can **escape**, not at what is merely awkward
elsewhere: a trailing space or a name like `CON` is left alone, because this
application does not get to decide what a repository may call its files.

Two entries that fold to the same key — NFC normalization plus full case folding
— are rejected rather than published. The archive dataset is case-sensitive and
does not normalize, so both spellings would survive here; a consumer copying to
APFS or NTFS would silently merge them and hold a tree that no longer matches the
manifest it verified against. The fold is deliberately a little stricter than any
single filesystem's rule, because refusing a pair of names is visible and
recoverable while silently merging two files is neither (`AD-16`).

## 6. Filesystem invariants

These hold at every instant an external observer could look, including
immediately after a crash. Each is directly testable.

### Identity and location

- **`FS-01`** — `.hfcache-root` contains the archive's identity as versioned JSON,
  including a UUID that must equal the configured `storage.archive_id`.
- **`FS-02`** — Before any mutating command proceeds, the archive root must be
  proven to be a mount point distinct from its parent, of an NFS/NFSv4 filesystem
  type, mounted read/write.
- **`FS-03`** — A mismatch between the sentinel UUID and the configured
  `archive_id` is fatal. It is never repaired, regenerated, or ignored.
- **`FS-04`** — `.store/staging` and every destination it is renamed into are on
  the same filesystem as the archive root, so publication is always a `rename(2)`
  and never a cross-device copy.

### Immutability

- **`FS-05`** — A publication instance directory
  `published/repos/<type>/<org>/<repo>/revisions/<sha>/<publication-id>/` is
  immutable once it has been renamed into place. The application never adds,
  removes, modifies, or re-modes a file inside it. It is only ever renamed away
  wholesale, to trash or quarantine.
- **`FS-06`** — A published manifest is immutable. Expected sizes and digests are
  never rewritten to match a later observation (`AD-13`, `AD-18`).
- **`FS-07`** — A repaired instance receives a new `<publication-id>` and a new
  manifest that copies the original expected path/size/digest set exactly and
  records `repair_of`. The original manifest is preserved byte-for-byte.

### References

- **`FS-08`** — `refs/current.json` and `refs/revisions/<sha>.json` are small
  versioned objects naming a full commit SHA, publication generation, publication
  ID, and the exact archive-relative tree and manifest paths. They are replaced by
  atomic rename, never edited in place, never appended to.
- **`FS-09`** — Every path inside a durable artifact is relative and is validated
  to remain under its root after normalization. A path field containing an
  absolute path, a `..` segment, or a symlink component is invalid. The root is
  the archive root for every artifact except a reference, whose `tree` and
  `manifest` are relative to `published/` — the directory a consumer actually
  mounts, and therefore the only base that resolves on the reader's side
  (`docs/schemas.md` §4.1).
- **`FS-10`** — Every reference that exists names a publication instance
  directory and a manifest that both exist and are complete. A reference is
  written only after both of its targets are durable.
- **`FS-11`** — `refs/revisions/<sha>.json` exists for exactly the set of SHAs the
  repository currently retains. `refs/current.json` names one of them.
- **`FS-12`** — A consumer that reads `refs/current.json` once and copies the tree
  it names either succeeds, or observes a failure it can retry by rereading the
  reference. It never silently copies a mixture of two revisions.

### Cache and blobs

- **`FS-13`** — Cache blob paths are obtained only through supported
  `huggingface_hub` cache-inspection APIs. The application never parses cache
  directory names to infer a blob location.
- **`FS-14`** — Cache content is deleted only through supported `huggingface_hub`
  cache-management APIs. No cache blob under `.store/hub` is ever removed by a
  direct filesystem call. A transaction-scoped repair cache under
  `.store/repair/<transaction-id>/hub` is application-owned scratch and is removed
  wholesale after its bytes are durable in a publication; this is the single
  documented exception and it never touches `.store/hub`.
- **`FS-15`** — Every source resolved for publication is verified to be contained
  by the operation's approved cache root — `.store/hub` for normal ingestion, one
  `.store/repair/<transaction-id>/hub` for repair — and to be a regular file.
  Devices, sockets, FIFOs, dangling links, and paths escaping the root are
  rejected. Hardlink staging additionally proves after link creation that the
  destination has the exact `(device, inode, size)` identity observed by this
  operation's hash. A mismatch removes the unproven staging entry and stops
  before publication; this transient identity is never written to a manifest or
  journal.

### Derived state

- **`FS-16`** — `published/catalog/*.json` is derived. It can always be rebuilt
  from immutable manifests plus references, and disagreement between the catalog
  and that authority is resolved in favour of manifests and references.

Historical tag snapshots under the approved metadata extension have only the
limited last-observed label authority described by decision 133. Publication
observations are derived and cannot override retained manifests/references.

### Transactions and unknown data

- **`FS-17`** — Every sync, publication, prune, purge, repair, and recovery mutation has
  a durable transaction journal under `.store/transactions/` whose checkpoints are
  appended only after the operation they describe is durable.
- **`FS-18`** — Staging, trash, quarantine, and repair directories are named by
  transaction ID. A directory in these areas is only ever acted upon when it
  matches that naming contract, has a journal, and exceeds the configured age.
  Explicit operator cancellation of proven empty staging may substitute
  confirmed writer termination for the age heuristic (§7.8.2).
- **`FS-19`** — Files and directories the application does not recognise are
  reported and preserved. Nothing outside the application's own naming contracts
  is deleted, moved, or rewritten (`AD-16`).
- **`FS-20`** — Each unique SHA has exactly one `publication_generation` for the
  life of the repository. Generations are allocated from the union of retained
  manifests and `audit/pruned/` records, are never reused, and may contain gaps
  left by crashes.

### Initialization

- **`FS-21`** — The explicit archive initialization operation is the only way to
  create the sentinel and initial required top-level directories. The optional
  supplemental metadata extension (decision 133) is created only after initialized
  preflight and does not change this initial required layout. Initialization is
  exposed by `archive init` and the guarded configured-target REST initialization resource (decision 117).
  It is an explicit operator action, never reached from a timer, sync, daemon
  startup, health check or automatic recovery path.
- **`FS-22`** — Initialization refuses a target that is not the expected
  read/write NFS mount, already has a sentinel, or holds unknown content or
  symlinks. The single exception is one pre-existing **empty** `published/`
  directory whose ownership and mode already match §5.2, which is adopted because
  TrueNAS requires it to exist before the consumer export can be defined. A
  non-empty, wrongly owned, or wrongly moded `published/` is still refused.
  "Correctly owned" means the same owner and group as the archive root, not a
  particular local uid: under the Mapall writer export both carry NAS-side ids
  with no local account, so that is the only form of §5.2's ownership rule the
  writer can evaluate. The retryable partial states are an incomplete subset of
  the required directories and a leftover `.hfcache-root.tmp-<16 hex>` sibling
  from an interrupted sentinel write; the retry removes the latter, which is the
  one deletion initialization performs and is on a file it owns.
- **`FS-23`** — Initialization writes `.hfcache-root` last, after the directory
  initial required structure is durable, so a sentinel's existence proves that
  initial layout. The optional metadata extension is not sentinel authority.

## 7. Transaction and crash-recovery boundaries

A crash is not an exceptional case to be handled once the happy path works. It is
the normal case that defines the design: the writer can lose power, lose its NFS
mount, or be killed at any instruction, and every resulting on-disk state must
have exactly one correct resolution.

### 7.1 Rules that hold for every transaction

**Decision 133 exception to FS-17/TX-01:** supplemental metadata replacements and
approved directory creation alone are independent atomic units, as specified in
[discovery](discovery.md). TX-07 unfinished-journal guards remain required before
new metadata work; there is no replay, cross-file commit or broader exception.

- **`TX-01`** — Every mutating operation opens a journal at
  `.store/transactions/<transaction-id>.json` before its first mutation, and the
  journal is durable before that mutation begins. **quarantine cleanup amendment
  (2026-09-14, decision 103):** explicit removal of already resolved, proven
  redundant staging quarantine uses the existing terminal publication and
  committed recovery journals as its durable authority (§7.8.1). It opens no
  new journal and changes no publication state; any interrupted removal is
  resumed by revalidating the remaining subset.
- **`TX-02`** — A checkpoint is recorded **after** the operation it names is
  durable, never before. The journal is a record of what has happened, not of what
  is intended (`AD-14`). This is why recovery can trust it without replaying.
- **`TX-03`** — Checkpoints are append-only with a strictly increasing
  `sequence`, and each carries **re-observable evidence**: archive-relative paths,
  file counts, digests. Recovery confirms a checkpoint by looking at the
  filesystem, not by trusting the record.
- **`TX-04`** — Every checkpoint is idempotent. Re-performing the operation it
  names, when its evidence already holds, is a no-op. This is what makes
  `recover --apply` safe to run repeatedly.
- **`TX-05`** — Every state-changing step is a single atomic filesystem
  operation. Multi-step "atomicity" by convention does not exist here.
- **`TX-06`** — Where a transaction can fail leaving either more data or less
  data, it leaves more. Over-retention is a reportable condition; deletion is not
  reversible (`AD-16`).
- **`TX-07`** — Every mutating command reconciles unfinished journals **before**
  contacting the Hub or changing archive state, under the same exclusive lock it
  will hold for its own work. Quarantine cleanup and supplemental-only refresh
  instead check for unfinished journals and refuse without recovering unrelated
  work. Supplemental refresh recognizes only validated committed-repair pending
  retirement as safe; it never applies repair, prune or cleanup (decision 133).

### 7.2 The atomic operations this design relies on

| Operation | Used for | Proven by |
| --- | --- | --- |
| `rename(2)` of a directory within the dataset | Publishing a revision tree, tombstoning, quarantining | `doctor` |
| `rename(2)` of a file over an existing file | Replacing a reference, publishing a manifest or catalog | `doctor` |
| `unlink(2)` of a single file | Removing a per-SHA reference | POSIX |
| `link(2)` within the dataset | Hardlink publication | `doctor` |
| `fsync(2)` on a file and on its parent directory | Making a rename's effect durable | POSIX |

Nothing else is assumed. In particular no lock file on NFS, no `O_EXCL` protocol
across hosts, and no ordering guarantee between two separate renames.

### 7.3 Publication transaction

`operation = "publication"`, one per repository per newly observed SHA.

A continuation-enabled sync may have several such transactions open at
checkpoint 2: one repository is being hashed or published while the single
download producer fills a later repository's canonical cache. They remain
independent transactions and the recovery matrix below applies to each one;
there is no queue-wide durable state or commit point.

| # | Checkpoint | Atomic act | Evidence |
| --- | --- | --- | --- |
| 1 | `staging_created` | — | Staging directory path under `.store/staging/<txn>/` |
| 2 | `download_completed` | — | Cache revision present; local-only completeness passed |
| 3 | `content_hashed` | — | Digest count, hashed bytes, reused-digest count |
| 4 | `staging_built` | — | Staging tree path, file count, pending manifest digest and reference comparison |
| 5 | `revision_tree_renamed` | rename dir | Published tree path, file count |
| 6 | `manifest_published` | rename file | Manifest path, manifest SHA-256 |
| 7 | `revision_ref_published` | rename file | `refs/revisions/<sha>.json`, publication ID |
| 8 | `current_ref_replaced` | rename file | New and previous `(commit_sha, publication_id)` |
| 9 | `catalog_rebuilt` | rename file | Catalog path, catalog SHA-256 |
| 10 | `publication_committed` | `rmtree` of `.store/staging/<txn>/` | `state = "committed"`, staging area absent |

The pending manifest is written into staging at step 4, **before** the tree is
renamed. That ordering is what makes a crash between 5 and 6 recoverable: the
published tree can still be validated against a manifest that already exists.

Step 4 records the proposed reference, the SHA-256 of the staged manifest and
the previous byte digests of current and the per-SHA reference. A null digest
records an absent reference. The writer checks both previous values before
promotion. Recovery checks the expected values at the recorded checkpoint and
recognizes a replacement that reached disk immediately before its checkpoint.
It preserves conflicting bytes for inspection. Checkpoints written before this
comparison was introduced retain their serialized recovery rules.

The writer keeps the original recovery manifest in staging, prepares an
identical file for publication, hashes it and keeps its descriptor open.
Step 6 renames the pinned file to the immutable manifest location and fsyncs
both parents. The reference commit performs no payload or manifest hashing.
Recovery can find the final manifest from step 4 even if the rename reached
disk before step 6 was recorded.

The last checkpoint discards the finished staging area. A directory under
`.store/staging` is how §7.8 recognises *unfinished* work, so one left behind by
a committed transaction reports a finished revision as outstanding and warns
`HFWRN004` about it once it ages past `sync.stale_staging_age_hours`. This is why
steps 4 and 5 record the staged paths **without** a path suffix: a later step in
the same operation moves or removes both, so the evidence is re-observable by a
person and is not asserted to still exist (decision 53's rule).

**Crash matrix.** Every row is a state an external observer can find, and has one
resolution.

| Crash point | On-disk state | Resolution |
| --- | --- | --- |
| Before 5 | Staging tree and cache partials only; no published change | Roll back. Quarantine the staging directory if it matches the naming contract and exceeds the stale age; the cache keeps its partials for the next resumable download |
| After 5, before 6 | Published tree exists, unreferenced, no published manifest | Roll forward if the staged manifest survives: validate the tree against it, then continue from 6. If the staged manifest is gone, the tree cannot be validated — quarantine it and report; never publish an unvalidated tree |
| After 6, before 7 | Tree and manifest published; no per-SHA reference | Roll forward: validate tree against manifest, publish the reference, continue |
| After 7, before 8 | Revision retained and discoverable, current switch outstanding | Complete the recorded reference comparison, including a deliberate return to an older SHA. For older journals without the comparison, replace current only for the newest retained generation. |
| After 8, before 9 | Revision is current; catalog stale | Roll forward: rebuild the catalog, which is derived and always reconstructible (`FS-16`) |
| After 9, before 10 | Everything published; journal open | Close the journal. No filesystem change |

At no point does the previous current revision become unusable: `current.json` is
replaced by a single atomic rename at step 8, and both the old and the new tree
exist on either side of it.

### 7.4 Prune transaction

`operation = "prune"`, triggered by the successful publication of a unique
revision beyond `storage.maximum_revisions`, or an explicit `prune --apply`
to finish deferred retention or apply a lower configured limit. One invocation
removes at most one eligible revision per repository; repeat a reviewed prune
after lowering the limit until no eligible excess remains.

| # | Checkpoint | Atomic act | Evidence |
| --- | --- | --- | --- |
| 1 | `plan_persisted` | rename file | Validated plan and, for single-revision pruning, original manifest digest and reference comparison |
| 2 | `cache_revision_deleted` | — | Cache scan shows the revision absent |
| 3 | `revision_ref_removed` | unlink | `refs/revisions/<sha>.json` absent |
| 4 | `tree_tombstoned` | rename dir | `.store/trash/<txn>/tree` present, file count |
| 5 | `manifest_tombstoned` | rename file | `.store/trash/<txn>/manifest.json`, digest |
| 6 | `catalog_published` | rename file | Catalog path and digest |
| 7 | `prune_logically_committed` | — | **The commit point** |
| 8 | `audit_record_written` | rename file | `audit/pruned/.../<pid>.manifest.json` and `.prune.json` |
| 9 | `trash_removed` | — | `.store/trash/<txn>/` absent |
| 10 | `containers_removed` | `rmdir` | The emptied `revisions/<sha>/` and `manifests/<sha>/`: those removed, and those kept because something remained |
| 11 | `prune_completed` | — | `state = "committed"` |

**Historical committed compatibility.** Before 2026-07-27, successful schema-1
prunes used exactly steps1–9 followed by `prune_completed`; `containers_removed`
did not exist. Recognize that exact complete sequence only for `state="committed"`,
with no error and a completion timestamp at or after its last checkpoint. It
remains resolved history and supplies no replay, cleanup or deletion authority.
Current writers still record every checkpoint in this table: an open transaction
cannot use the historical exception to omit container cleanup. Other missing,
reordered, unknown or unfinished sequences retain their existing refusal.
[Decision166](adr/decision-166.md) records the compatibility boundary.

**The per-SHA reference is removed before the tree is tombstoned** (step 3 before
step 4). The reverse order would leave a window in which a reference names a tree
that has already been renamed away, violating `FS-10`. Recovery does not need the
reference to find the tree — the persisted plan already names it.

Cache deletion at step 2 happens while all retained revisions are still
published, and uses supported `huggingface_hub` cache APIs only (`FS-14`). The published
hardlinks keep the bytes alive regardless of what the cache does.

**The commit point is checkpoint 7.** It divides the transaction into two
different failure regimes:

| Failure | Behaviour |
| --- | --- |
| Before checkpoint 7 | **Roll back.** Restore the manifest, the tree, the per-SHA reference, and the catalog, so all previously retained revisions are published again. Cache deletion may already have happened; that is harmless, because the publication hardlinks hold the bytes. Report `HFRET001`–`HFRET004` and warn `HFWRN001` for temporary over-retention |
| At or after checkpoint 7 | **Never republish.** One fewer revision is consumer-visible and the complete manifest is still recoverable from trash. A failure in steps 8–10 leaves the journal open at the last recorded checkpoint; `recover` reports the prune as `complete_prune` and finishes only the cleanup, and `HFWRN002` comes from observing the outstanding tombstone during reconciliation |
| Rollback itself fails | `HFRET005`, `state = "needs_operator"`. The transaction stops and preserves everything it holds |

**Checkpoint 10 removes the containers steps 4 and 5 emptied.** Tombstoning moves
The publication *instance* and its manifest out, and both live one level below a
`<sha>` directory — so `revisions/<sha>/` and `manifests/<sha>/` are left holding
nothing, inside the consumer-visible subtree. Nothing derived is wrong when they
linger: `list`, `status`, the catalog, `next_generation`, and `verify` all resolve
through references. But they accumulate one pair per pruned SHA, and a consumer
listing `revisions/` sees SHAs the archive does not retain.

It sits **after** the commit point, in the cleanup regime, for the same reason
steps 8 and 9 do. Before checkpoint 7 the transaction can still roll back, and
these containers are exactly where the rollback puts the tree and manifest back;
removing them earlier would mean recreating them on the one path that must not
acquire new failure modes. A crash between 7 and 10 therefore leaves the
containers behind, `recover` reports the prune as `complete_prune`, and finishing
it removes them.

The atomic act is `rmdir`, and that is the entire safety argument. It refuses a
directory that still holds anything, so the two states in which a container must
survive need no detection of their own:

- A **repair** in its grace period leaves the retired instance beside its
  replacement (§7.5), so `revisions/<sha>/` holds two instances.
- A SHA that was pruned and later **re-observed** is republished into the same
  container under a new publication id.

`rmtree` would remove both. It is not used here: `FS-19` permits removing a
directory proven empty, not one decided to be unwanted.

The archive never manually deletes a cache blob to force the retained count
(`FS-14`), and no upstream error or configuration edit ever reaches this
transaction (`AD-06`).

#### Purge variant — complete unmanaged repository

`purge --apply` reuses `operation = "prune"`, the checkpoint sequence above,
and checkpoint 7 as its commit point. Its persisted `PurgePlan` names every
active revision. Before opening the journal, planning proves the repository has
exactly one current reference, one per-SHA reference/tree/manifest for every
selected revision, and no unrecognized shallow entry. A repair instance still
in its grace period or any unexplained entry refuses purge (`HFRET001`).

The atomic acts at checkpoints 3–5 widen from one revision to the whole
repository: rename `refs/` to `.store/trash/<txn>/refs`, rename `revisions/` to
`.store/trash/<txn>/revisions`, then rename the repository's manifest directory
to `.store/trash/<txn>/manifests`. Moving all references first preserves
`FS-10`. A purge-only `repository_container_removed` checkpoint follows step 5:
`rmdir` proves the now-empty repository container absent before catalog rebuild.
It is a permitted conditional checkpoint, not part of ordinary prune's sequence.

Before checkpoint 7, recovery restores revision trees and manifests before it
restores `refs/`, rebuilds the catalog, and marks the transaction failed. At or
after checkpoint 7, recovery never republishes: it writes every original
manifest byte-for-byte plus a `PrunedRevisionRecord` whose reason is
`operator_requested_repository_purge`, removes the transaction-owned tombstone,
and removes only empty namespace containers with `rmdir`. A command purging
several repositories is one transaction per repository; earlier committed
repositories stay removed if a later repository fails, and retry plans only what
remains. This is deletion with bounded failure, not cross-repository atomicity.

### 7.5 Repair transaction

`operation = "repair"`. The distinguishing property is that repair must not be
able to launder corrupt bytes into the expected value (`AD-13`).

| # | Checkpoint | Atomic act | Evidence |
| --- | --- | --- | --- |
| 1 | `evidence_preserved` | — | Findings, original reference bytes' digests, manifest digest and configured retirement grace |
| 2 | `isolated_cache_created` | — | `.store/repair/<txn>/hub` exists and is empty |
| 3 | `isolated_download_completed` | — | Complete snapshot present in the isolated cache only |
| 4 | `verified_against_original_manifest` | — | Every path, size, and digest matches the original manifest |
| 5 | `staging_built` | — | Staging tree path, file count and replacement manifest digest |
| 6 | `replacement_tree_renamed` | rename dir | New instance path under a new publication ID |
| 7 | `replacement_manifest_published` | rename file | New manifest path and digest |
| 8 | `replacement_reverified` | — | The published replacement re-read and confirmed |
| 9 | `revision_ref_switched` | rename file | `refs/revisions/<sha>.json` names the new instance |
| 10 | `current_ref_switched` | rename file when the repaired SHA is current | Switch result and UTC retirement time |
| 11 | `catalog_rebuilt` | rename file | Catalog path and digest |
| 12 | `retirement_record_written` | rename file | Retirement record path, digest and grace expiry |
| 13 | `implicated_cache_revision_deleted` | — | Canonical cache revision absent |
| 14 | `isolated_cache_removed` | — | `.store/repair/<txn>/` absent |
| 15 | `repair_committed` | `rmtree` of `.store/staging/<txn>/` | `state = "committed"`, staging area absent |

Checkpoint 4 is the gate: if any expected digest differs from the original
manifest, the transaction stops with `HFRET006` and the published revision is
unchanged. Newly observed bytes never become the new expectation.

Checkpoint 8 is the second gate: the replacement is re-read from its published
location before any reference moves, so a reference only ever switches to an
instance that has been verified where it now lives.

**Crash between 9 and 10** is the interesting case: `refs/revisions/<sha>.json`
names the new instance while `refs/current.json` still names the old one. Both
trees exist — the old one is inside its grace period — so `FS-10` holds and no
consumer sees a dangling reference. Recovery checks both references against
their original and proposed values before completing the switch. It resumes
checkpoints 11 through 15 in the original journal. The grace interval starts
when the final switch decision is durable. An interrupted older repair with
insufficient evidence stays open for inspection.

The retired instance stays at its original locator until
`grace_expires_at`, so an in-flight consumer copy can finish. After expiry a
separately checkpointed cleanup runs:

| # | Checkpoint | Atomic act |
| --- | --- | --- |
| 16 | `retired_tree_quarantined` | rename dir into `.store/quarantine/<txn>/` |
| 17 | `retired_manifest_archived` | rename file into `audit/repairs/` |
| 18 | `repair_cleanup_completed` | — |

Quarantined evidence is retained until an operator confirms storage health and
explicitly approves its removal. The application never deletes it on a schedule.

### 7.6 Sync run transaction

`operation = "sync"`, one per invocation, wrapping the per-repository publication
transactions and linked to them by `run_id`.

| # | Checkpoint | Evidence |
| --- | --- | --- |
| 1 | `run_started` | Run ID, configuration fingerprint, archive ID |
| 2 | `preflight_passed` | The `FS-02`/`FS-03` storage preflight results |
| 3 | `journals_reconciled` | Transaction IDs reconciled, or none found |
| 4 | `repositories_processed` | Per-repository status set |
| 5 | `catalog_rebuilt` | Catalog path and digest |
| 6 | `run_report_written` | Run report path |
| 7 | `run_completed` | Aggregate exit classification |

A crash anywhere leaves the per-repository journals as the authority; the run
journal exists to correlate them and to prove that reconciliation happened before
Hub contact.

Two consequences follow from that. The run journal is opened before the run may
touch anything (`TX-01`), so it is itself unfinished for as long as the run
executes and the run **excludes itself** from what it reconciles at checkpoint 3 —
a transaction cannot recover itself. And a run journal a crash left open has one
resolution whatever checkpoint it reached: close it. It owns no filesystem state,
and the one whole-run step that changes the archive — the sync run's catalog
rebuild — reads configuration to decide which repositories are managed (`AD-06`),
which recovery does not take. The next run performs it; the catalog is derived
(`FS-16`).

A commissioned scoped writer records its original allocation in the run and
publication journals. At run preflight, the issuer identifies live sibling
journals by transaction ID and original kernel custody. The worker records
those IDs and any repair still inside grace. An unexplained open journal
requires wider recovery. The catalog swap supplies the same digest to both
journals. A stopped attempt requires independent verification of the original
report, published bytes, checkpoints and allocation before release.

A run whose exit classification is not `0` still records checkpoint 7 and commits.
The run transaction completed; which repositories failed is what the durable run
report and that checkpoint's evidence carry.

### 7.7 Recovery transaction

`operation = "recovery"`. `recover --dry-run` performs the analysis and writes
nothing. `recover --apply` opens this journal and records one checkpoint per
remediation, each naming the transaction it resolved and the evidence it
observed, followed by `recovery_report_written` and `recovery_completed`.

Recovery is permitted to: quarantine abandoned staging that matches the naming
contract; finish a publication from checkpoint 5 onward; rebuild the catalog;
repair a reference when checkpoints and valid manifests identify exactly one
correct target; roll an interrupted prune back or forward across its commit point;
finish a repair's second reference switch; and close a §7.6 run journal, which
holds no state of its own.

Recovery is **not** permitted to: replace an expected digest; choose a current
revision by modification time; delete unknown data; resolve a state that two valid
executions could both have produced; or act on a journal whose schema version it
does not know.

### 7.8 Stale artifacts and unknown data

`.store/staging`, `.store/trash`, `.store/quarantine`, and `.store/repair` are
addressed by transaction ID (`FS-18`). An entry in one of these areas is acted on
only when all three hold: its name matches the transaction-ID grammar, a journal
for that transaction exists, and its age exceeds `sync.stale_staging_age_hours`.
The explicitly supervised empty-staging cancellation in §7.8.2 is the narrow
exception to that age requirement.

Anything failing those conditions is reported as `HFWRN003` and preserved. The
application has no code path that deletes a file it cannot explain (`FS-19`,
`AD-16`).

#### 7.8.1 Explicit cleanup of recovered staging quarantine

**quarantine cleanup amendment (2026-09-14, decision 103).** `quarantine --dry-run` and
`quarantine --apply` require explicit transaction IDs. Only abandoned publication
staging already moved into quarantine by a committed recovery operation is
eligible. Its source journal must be a completed, failed publication with the
recognized recovery rollback reason and checkpoints strictly before publication.
The matching committed recovery checkpoint must name that source transaction,
its quarantine path, and the original staging path. Repair evidence and trees
quarantined because their validation manifest was lost remain outside this
command's authority.

The plan validates every requested entry before any removal. The root may be
empty or contain only a real `tree/` directory and its descendants. Every
nonempty file must have a matching path, size, and digest in the same
repository's current retained publication manifest. Both the current file and
the quarantined file are read and hashed against that digest. Symlinks, special
files, unexpected root entries, inconsistent references, and unexplained journal
evidence refuse cleanup. Empty directories need no replacement content.

Apply holds the ordinary writer lock and the archive identity/preflight guards,
refuses unfinished transactions, and revalidates before deletion. It unlinks
only individually proven redundant files, then uses bottom-up `rmdir` for
directories; a directory with unexpected contents refuses removal. Every
completed removal is made durable. Original journals, recovery reports,
published references, manifests, and retained files remain unchanged.

This cleanup has no publication commit point to roll back: the source operation
was already resolved, and every discarded byte has a freshly verified retained
copy. A crash leaves a subset of the same redundant files and empty directories.
The same explicit command revalidates that subset and resumes; an already absent
target with valid journal provenance is a successful no-op. The CLI envelope
reports plans and applied results; no durable JSON shape or checkpoint vocabulary
is added. Quarantine is never removed automatically or through an implicit
all-entries selector.

Journal inventory still refuses unreadable records, unsupported fields, and
unfinished work. A completed journal unrelated to the selected staging does
not have to match the current checkpoint sequence: it supplies no deletion
authority. The selected publication journals and their matching committed
recovery proofs must pass the full checkpoint checks (quarantine cleanup, decision 105).

#### 7.8.2 Explicit cancellation of an interrupted download

**quarantine cleanup amendment (2026-09-14, decision 104).** An operator may intentionally
stop an identified sync to perform maintenance and resume its cached download
afterward. For that exact run only, confirmed actual writer/executor termination and possession
of the exclusive writer lock may replace the age heuristic when the publication
journal records only `staging_created` and its staging root/tree contain no
files or unexplained entries. Run ID, transaction IDs, repository, commit, and
checkpoint evidence must match the reviewed interruption; any other unfinished
transaction refuses this supervised procedure.

Use the installed application's `plan_recovery` with an explicit zero-hour
threshold for this reviewed scope, then its ordinary journaled `apply_recovery`
under the standard preflight and lock. Review the exact plan before applying;
rebuild it under the lock, use the real current time, and preserve the configured
staleness threshold. This is an operator procedure, not an automatic recovery
policy or a general CLI age override. Recovery closes the interrupted run and
quarantines its empty staging using the existing durable records. Published
references and all Hub download-cache files remain untouched. The new empty
quarantine may then be explicitly cleaned under §7.8.1 before restarting sync.
A valid early download journal may have no publication ID; completed recovery
provenance still establishes ownership of that staging transaction.

**bounded runner and private verifier clarification (2026-10-17, decision 115).** With API-backed execution,
The CLI or its scheduled service is an observer, while the daemon lane or private
verifier owns the work. Stopping that client, closing a browser or losing HTTP does
not establish writer termination. Identify the exact operation/domain run and
the real executor, prove it has ended, then acquire the common archive flock and
apply the same narrow evidence checks above. A released lock or PID alone is
insufficient. This does not waive the normal stale-age policy or activate a new
cancellation endpoint. The shipped scheduled services are API observers, not archive executors;
compatible API/verifier reconciliation and drain retain this boundary.

**scheduled observation clarification (2026-10-18, [decision 121](adr/decision-121.md)).**
The packaged sync/verify services are observers with retained pending handles.
Stop API activation and drain the actual daemon while its private verifier remains
available for exact outcome handoff, then stop/drain private activation/service
and prove actual executor termination before mount/release/recovery work. Never
delete handles or lock inodes to make quiescence appear true. The original exact
run/transaction, empty `staging_created`-only evidence, exclusive lock and review
conditions remain mandatory; no general cancellation/zero-age endpoint is added.
Repository rehearsals do not prove installed no-IP/SELinux/NFS behavior.

### 7.9 What stops the machine

Automatic recovery halts, sets `state = "needs_operator"`, and changes nothing
when it encounters:

| Condition | Code |
| --- | --- |
| A journal `schema_version` it does not know | `HFTXN001` |
| A checkpoint combination no valid execution can produce | `HFTXN002` |
| Journal evidence that contradicts the filesystem | `HFTXN003` |
| Two equally valid resolutions | `HFTXN004` |

Each stops the *mutating* command with exit `20`, before Hub contact. `status`,
`list`, `verify`, and `recover --dry-run` still run, so an operator always has a
way to inspect an archive that has stopped accepting writes.

## 8. Framework boundary

The sequences in §7 look like workflows. They are not implemented as one.

- **`FW-01`** — Version 1 is ordinary deterministic Python functions plus typed,
  append-only checkpoint records. There is no workflow engine, state-machine
  library, task queue, DAG framework, actor system, or agent framework.
- **`FW-02`** — Transaction journals are **records of durable filesystem facts**,
  not an orchestration substrate (`TX-02`). Nothing reads a journal to decide what
  to do next during normal operation; journals are read by recovery, to learn what
  already happened.
- **`FW-03`** — The runtime dependency set is `huggingface-hub`, `pydantic`, and
  `typer`, plus whichever transfer backend the resolved `huggingface-hub` version
  requires. TOML parsing, JSON, hashing, filesystem operations, locking, and
  logging use the standard library.
- **`FW-04`** — A new runtime dependency is justified only by a material
  correctness benefit that the standard library cannot provide. Convenience,
  familiarity, and reduced line count are not sufficient. Each addition is
  recorded as a decision with its rationale.

**Why.** The sequence here is fixed, linear, and single-writer. Every branch is a
failure branch, and every failure branch is already fully specified by §7's crash
matrices. A workflow engine would add a second source of truth about state —
alongside the filesystem, which is the actual authority (`AD-12`) — and turn a
crash matrix that can be read in one document into an interaction between the
engine's persistence model and ours. The engine would also need its own durable
store, which is exactly what `AD-12` exists to avoid.

**When to revisit.** If later requirements introduce **branching workflow graphs**,
**human approval states**, or **durable distributed orchestration**, the answer is
Pydantic AI — not a different workflow framework, and not an incremental
home-grown engine accreted inside `hfcache`. Reaching for a general abstraction
before one of those three conditions holds is the failure mode this boundary
exists to prevent.

<a id="2026-10-17-rest-service-boundary-amendment"></a>

### REST service and execution boundary

Decisions [108](adr/decision-108.md) and [109](adr/decision-109.md) narrowly
qualify FW-01/FW-03. Typed services retain ordinary domain functions and archive
authority. Base HTTPX/HTTPCore, optional server FastAPI/Uvicorn and optional MCP
FastMCP supply maintained verified transport/protocol/lifespan/authentication
benefits under FW-04; they do not supply domain orchestration.

The 2026-10-20 [administrator verifier amendment](adr/decision-146.md) also
qualifies FW-03/FW-04: the optional server closure directly requires the already
locked cryptography50.0.2 public Argon2id implementation. Canonical fixed resource
parameters are checked before work. Two dedicated verification workers and eight
waiting slots do not share operation/metadata execution capacity. This supplies a
maintained password hash absent from the standard library, with no handwritten
cryptography or dependency added to base readers. The [server](server.md) and
[security](security.md) contracts define provider, throttling, CSRF and drain.

The sole domain task-queue exception is one bounded FIFO execution lane with
non-resuming service-private receipts. No DAG, broker, archive database, automatic
replay, checkpoint orchestration, or in-app scheduler is permitted. A receipt
never supersedes archive evidence. [API](api.md) and [server](server.md) state
current contracts and capabilities.

<a id="2026-10-18-optional-mcp-transport"></a>

### Optional MCP transport

[Decision 124](adr/decision-124.md) implements decision 108's standalone FastMCP
exception for the optional metadata protocol. The optional `mcp` extra
supplies maintained streaming protocol/auth/lifespan behavior; base and REST-only
installations stay independent. One explicitly composed application retains REST
startup/ownership and a production shared-registry MCP-reader verifier. Disabled
MCP imports/resolves neither package nor credential. No automatic OpenAPI tool
conversion, command/job path, workflow framework or durable authority is added;
exactly fourteen curated read-only tools have no execution authority. Existing
FS/TX and whole-archive rules stand.

<a id="2026-10-18-curated-mcp-metadata-capability"></a>

### Curated MCP metadata capability

[Decision 125](adr/decision-125.md) and its discovery amendment expose fourteen explicit typed metadata
tools through a narrow read protocol and app-owned bounded metadata offload.
Tools receive no SDK app/request context, commands, Hub/credential resolver or
writable helpers; no resources/prompts or automatic OpenAPI conversion exists.
Explicit manifest/report projections preserve full-source header meaning and
exact original identities while bounding collection pages. Full-content/policy/
scope-bound cursors refuse changed continuation, and vanished exact publications
never become newer current content. Existing FS-08–12/16, unknown confidence,
whole-archive authorization and consumer verification remain; no domain algorithm,
durable/config schema, dependency, job authority or production change is added.

<a id="execution-context-and-process-boundaries-2026-10-17"></a>

### Execution context and process boundaries

[Decision 111](adr/decision-111.md) amends the process-per-CLI assumption in
logging decision 64. The module-level event vocabulary remains closed, but its
correlation is now an immutable `ContextVar` snapshot: a domain run ID plus
optional server-generated request and operation IDs. Scope exit restores earlier
bindings after success or exceptions. Event emission captures the snapshot in
the log record, so formatting on a later context cannot change provenance.
Service read-offload submissions copy context deliberately. AD-19's producer
binds only the correlation and explicit preparation grant in a fresh context.
Run/report identities and individual transaction journals retain their existing
relationships; transport IDs never replace them or enter durable archive schemas.

Daemon logging installs one request-neutral handler and startup level; no
request quiet/verbose preference can change them. Isolated CLI startup retains
its own configuration. Credential loaders register exact opaque values before
use, and shared sanitization protects logs, problem diagnostics and application
exception output as well as recognizable token and signed-URL shapes.

Shared verification constructs no Hub client or credential and never mutates
process-wide networking environment. `offline.initialize_offline_process()` is
reserved for dedicated-process startup before Hub imports/use; its permanent
`HF_HUB_OFFLINE=1` is a library guard, not an IP-socket sandbox. The shipped
native/rootless verification profiles retain offline/no-IP policy through
persistence. The private executor owns that boundary; there
is no network-enabled ASGI fallback. Durable `invocation_mode` remains
`systemd`/`interactive` and describes the executing host process, not submitter
or timer provenance. Separate API receipts carry credential-class submitter metadata.

<a id="server-configuration-and-authentication-primitives-2026-10-17"></a>

### Server configuration and authentication primitives

[Decision 112](adr/decision-112.md) implements the scoped dependency addition:
HTTPX is a direct base dependency; FastAPI/Uvicorn and required transitives are
in the optional `server` extra. The standard library retains TOML, JSON, hashing,
files, locking and logging. Maintained verified transports, HTTP parsing and ASGI
security/lifecycle interfaces justify the FW-04 exception; domain orchestration
and archive authority remain unchanged. The gate installs the extra, while base
CLI imports need no optional server package. The base/server profile needs no FastMCP; the optional MCP extra is separate.

`ServerConfig` is strict, frozen and independent of archive policy. Transport/auth
changes require restart. `InstalledPolicy.snapshot()` reloads archive policy
without mutating earlier snapshots and refuses changed root/UUID authority.
Explicit protected files or named systemd credentials supply fixed REST
reader/writer capability principals; required writer failure stops startup and
an unprovisioned optional reader grants no access. Opaque values are registered
for redaction, duplicate credentials refuse startup, and comparisons are
constant-time. A small optional FastAPI bearer adapter reuses the verifier.
The HTTP lifespan owns listener protection; the bounded runner and private
verifier own execution. Receipts store nonsecret principal identity, never
credential values. Whole-archive authorization, AD-21 and immutable archive
schemas retain their existing meaning. [Server](server.md) records every key
and the current resource and deployment boundaries.

[Decision 152](adr/decision-152.md) permits a root:root `0440` credential
alternative with exactly five Linux version-2 ACL entries: owner-read,
effective-service-UID read, owning-group none, read mask and other none.
The protected reader checks the ACL through its pinned readable descriptor
before and after the bounded read, then rechecks inode metadata. Parent
traversal uses no-follow `O_PATH` handles and requires search access; the leaf
requires actual read access and the configured sandbox's SELinux permission.
Provision the source and its access independently: authentication changes no
ACL, directory permission or confinement. Ordinary group-authorized sources,
credential classes and host authority retain their existing policy.

<a id="unix-client-resource-ownership-2026-10-18"></a>

### Unix client resource ownership

[Decision 119](adr/decision-119.md) promotes already-locked HTTPCore 1.0.9 to a
direct base dependency (`>=1.0.9,<2`). A narrow Unix-only HTTPX public transport
uses its public connection-pool/network interfaces and closes owned sockets on
failed connects and response cleanup. This fixes an observed unavailable-API
descriptor leak while retaining maintained HTTP framing/pooling. TCP/TLS stays on
HTTPX; no IP fallback, private pool mutation, global patch or suppressed resource
warning is permitted. This is the scoped FW-03/FW-04 amendment; no new package,
version, orchestration framework or durable authority is added.

<a id="authenticated-metadata-transport-amendment-2026-10-17"></a>

### Authenticated metadata transport

[Decision 113](adr/decision-113.md) adds an injectable read application and
explicit foreground `serve` bootstrap. One authenticated lifespan, private daemon
lock and bounded metadata pool serve Unix/TCP, with direct TLS only on TCP.
Every HTTP surface, including errors/docs/schema, authenticates before routing
and validation. Requests carry server-generated correlation; work/response limits
and typed safe errors preserve domain classifications. Shared no-follow metadata
readers cover legacy status/list/catalog/latest-report/health/estimate paths and
preserve tolerant unknown confidence without repair or archive creation.

Wire pages and bounded parsed-evidence JSON streams remain separate from durable
archive models. Cursors bind scope/policy and paged-row content; stale walks fail
409. Exact reference locators remain published-relative and manifest tree fields
remain archive-relative. Archive inspection is diagnostic, not sentinel proof
for every metadata request. Metadata reads have no bulk-file, job-submission or
mutation capability; typed command routes and curated MCP have separate
boundaries. The daemon bootstrap has no success
stdout Envelope; its classified startup failures retain normal JSON errors.

[Decision 149](adr/decision-149.md) keeps exact foreground Unix ownership through
main-thread default-SIGTERM replay in a non-PID1 process. After owned socket
identity/mode bookkeeping, a private pending-once unwind encloses the original
listener close/unlink/pinned-parent cleanup. Only afterward are the original
handler and SIGTERM delivery restored. Graceful application joins, signal exit,
custom/ignored handlers, PID1 and manager-owned activation retain their existing
semantics. No forced-death cleanup or deletion of an unknown/replaced node is
promised.

<a id="authenticated-web-artifact-amendment-2026-10-20"></a>

### Authenticated web artifacts

[Decision 147](adr/decision-147.md) adds an optional strict-TypeScript React SPA
served by that same application lifespan, Unix upstream and existing Caddy TLS
endpoint. The application authenticates the complete UI namespace with the
[bounded administrator provider](adr/decision-146.md); REST bearer and read-only
MCP retain their existing authentication. Caddy gains no global Basic gate,
frontend service, public static exception, archive/policy mount or runtime Node.
Shipped assets belong in the existing pinned UBI 10 micro API image.

Enabled startup verifies a canonical independently versioned manifest and actual
installed wire/build identity, captures at most 64 MiB of protected local indexed
file bytes, and renders at most two bounded inert HTML variants. A retained root
descriptor and bounded traversal replace request-time path reopening. Protected
mount identities exclude archive, configuration, state, credentials and listeners
without probing archive targets. Disabled UI performs no asset/mount-table I/O.
Capture precedes operation-store construction/reconciliation and runner startup;
shutdown stops admission and joins actual streams before releasing captured
resources and the instance lock. UI sends have separate finite admission,
chunk and absolute time bounds, independent of the metadata pool.

Plain authenticated bootstrap exposes configured UUID, exact safe principal,
explicit capability/workflow availability and validated local paths/build identity. It
makes no live archive-health claim. The browser validates bounded JSON, inert
metadata and platform cryptographic build bindings before mounting. Missing
bootstrap or main JavaScript preserves the inert reload page. Explicit version
checks never reload automatically, discard operation handles or replay requests.
Only recognized GET/HEAD navigation returns HTML; errors/assets/API/MCP retain
their own contracts. [Schemas §18.3](schemas.md#183-web-release-manifest-and-ui-bootstrap),
[API](api.md) and [server](server.md) define exact fields, limits and headers.

Raw JSON operation links retain their identity while `Location` uses the single
URI-path encoder. Reject leading double-slash prefixes globally; UI-only origin
and prefix ceilings do not narrow backend-only configurations. No archive format,
publication identity, job authority, host permission or no-replay rule changes.

<a id="protected-host-reader-amendment-2026-10-21"></a>

### Protected host reader

[Decision150](adr/decision-150.md) supplies the separate fixed root reader from
decision141. The online API remains unprivileged; only it receives the protected
Unix address. No archive/Hub authority, manager/engine socket or generic dispatch
is added. Actual native MainPID or rootless init TGID, original peer pidfd,
per-fragment credentials, independent selected-release index/policy and pinned
startup address all precede a bounded read. The fixed account observer uses only
standard-library protected bootstrap copies and fixed read-only manager/engine
queries. Unknown authority is an explicit all-false projection.

Basic human archive/Hub/control requests require fresh category proof before
admission and queue dispatch, outside metadata/store/domain locks. Existing
bearer and read-only MCP semantics stand; operation observation needs no helper.
Known pre-handoff denial fails the original receipt without executing or invoking
worker reconciliation. Possible handoff retains original uncertainty/no-replay
rules. Configuration and schedule writes require their separate durable
effect/outcome contracts and protected grants. [Host administration](host-administration.md) owns exact protocol,
deployment/policy/address schemas, budgets and supported-profile obligations.

<a id="durable-admission-and-observation-amendment-2026-10-17"></a>

### Durable admission and observation

[Decision 114](adr/decision-114.md) implements decision 109's bounded registry
without adding an execution engine. Independently versioned local JSON receipts
are the authoritative operation/key binding, durably written before acknowledgement
or runnability; indexes are derived. Fixed credential-class principals survive
rotation. Raw keys, bearers and candidate bodies are never stored; the canonical
request digest is a comparison value, not an instruction to resume work.

Authenticated REST readers may observe all operation metadata/results under
AD-21; key lookup alone is restricted to the caller's namespace. Startup never
replays or automatically queues old work. The receipt store supports explicit interruption classification; the API runner
and private verifier first reconcile exact surviving execution. Retain
interrupted, ambiguous, malformed, unknown-version and nonterminal records;
refuse count/space admission rather than evicting unexpired 30-day key bindings.
Only validated terminal success/failure state may expire. Missing history is
uncertainty, not nonexecution or a reason to replay archive journals.

This scoped FW-01 exception retains FW-02, AD-12/14/16, ordinary domain functions,
archive flock and every FS/TX boundary. The independent control-state schema does
not widen archive JSON. The receipt store owns durable admission/observation. The API runner owns the
heavy lane and stale-policy guard; typed command routes delegate to services and
the private verifier. Optional MCP retains its separate read-only boundary.
See [schemas §13](schemas.md#13-service-private-operation-control-state),
[API lifecycle](api.md#admission-idempotency-and-lifecycle) and
[uncertain-submission recovery](recovery.md#preserve-four-kinds-of-authority).

<a id="bounded-lane-and-private-verifier-amendment-2026-10-17"></a>

### Bounded lane and private verifier

[Decision 115](adr/decision-115.md) implements the one-lane exception without
replacing local cross-process locking. Trusted context-scoped hooks give the
service one absolute queue/lock deadline and a fresh fingerprint comparison
inside its own flock before preflight/mutation. Zero wait permits only an idle
single attempt. Metadata uses a separate bounded pool; drain joins the lane and
sync producer before releasing their safety ownership.

The private verifier accepts only strict bounded peer-checked scope/operation/
fingerprint messages, owns complete verification persistence and retains exact
outcomes in the existing independent local schema. The daemon never spawns a
generic command or runs production verification in-process. Restart imports an
exact terminal outcome or awaits an exact live worker without resubmission.
The client's optional explicit socket-owner UID is separate from its exact
kernel-peer UID ([decision 148](adr/decision-148.md)). Omission retains the legacy
resolved-peer ownership rule. Native system-manager activation preserves the
service-owned node, root listener-creator credential and unprivileged accepting
worker as separate facts; rootless worker-created listeners retain their equal
owner/peer identity. Parent, inode, mode, worker ownership and caller checks stay
mandatory. No identity is inferred from a process label or substituted for another.
Unsafe/unavailable status preserves active receipts and closes execution across
restarts, while healthy metadata stays available; only trusted missing/interrupted
evidence permits parent interruption. A private durable `running` label without
an owned live thread does not prove liveness.

Typed routes retain public submission. Native activated services and rootless
worker-created listeners apply profile-specific credential masks/no-IP policy;
actual enforcement requires installed evidence.
Startup offline initialization
is only a library switch. See [server](server.md), [API lifecycle](api.md#admission-idempotency-and-lifecycle),
INV-014/015 and the [supervised recovery boundary](#782-explicit-cancellation-of-an-interrupted-download).

<a id="fixed-host-action-lane-amendment-2026-10-27"></a>

### Fixed host-action lane

[Decision156](adr/decision-156.md) adds one separately bounded non-archive lane
for the two fixed schedule/observer routes, reusing the same admission store and
runner lifecycle. It has one executing and at most one queued action, with route-
scoped startup interruption and drain ownership. The existing domain lane,
verification delegation and original archive flock remain single. Host effects
run through the independently protected helper without acquiring that archive
flock; stopping a proven original observer never cancels its accepted backend
work. Both admissions stop and both lanes drain while the helper remains usable.
Unknown host effects halt only their lane and preserve original evidence; no
startup reconstructs a request for execution. INV022 and the
[host contract](host-administration.md#fixed-schedule-observer-and-journal-operations)
define exact identity, authority, outcomes and finite diagnostic limits.

Installed native conformance also requires explicit optional observer confinement:
one protected/indexed fixed context fragment selects the dedicated SDK domain and
state label. Unproved default context is insufficient; init_t is not a signal
target. Fresh manager
and original process SID proof gates only observer control; schedule authority and
ordinary version1 scheduling/read/configuration remain independent. No unconfined
fallback, runtime relabel or broad process-signal permission follows.

## 9. Contract authority

Durable formats carry explicit independent versions and refuse unsupported
state; schema-version equality alone does not prove compatibility. Every mutation
has the atomic boundary/evidence named in §7. Requirements never depend on full
Git history or execution of repository-supplied code. Complete snapshots resolve
to immutable SHAs; dependency detection parses static metadata only.

Architecture, configuration, schemas, CLI and security are current contracts.
Behavior contradicting a contract requires an explicit contract change with its
technical rationale and validation. Stable invariants and ADR amendments retain
the resulting constraints and compatibility limits.

## Copy publication mechanics

Explicit copy publication copies resolved regular-file contents, never cache
symlinks. Copy each file to a temporary path and atomically rename it into
staging after verifying its size and SHA-256 against the ingestion digest.
Validate the complete landed tree before promotion. Capacity admission includes
the projected duplicate allocation; actual logical copied bytes follow the landed manifest and publication mode.
These logical counts do not measure storage-layer physical allocation. Staging and its final publication still share a filesystem
for atomic promotion (`FS-04`).

## Explicit database authority profile

Negotiated durable jobs retain one SQL owner and the deployment's original
exclusive archive lock. The controller's original archive identity remains
the compatibility anchor. An authenticated target-aware worker additionally
binds the admitted job's physical target, archive UUID, spec version and
digest to its execution lease. The selected archive supplies its own cache,
staging directories, publication tree, journals and reports. The control
database, execution slot and original lock remain deployment-local.

[Decision 168](adr/decision-168.md) and the [durable jobs contract](jobs.md)
narrowly amend FW-01/FW-02 and the non-resuming lane/scheduler exclusion for an
explicitly selected database authority profile. It is not yet selectable.
Standard-library SQLite owns product intent, executable commands and bounded
application scheduling after tested drain/import/backup/verify/cutover. Domain
publication remains deterministic guarded functions with filesystem checkpoints;
there is no general workflow language or new runtime dependency. Legacy receipts
remain non-replayable history. Protected bootstrap/helper authority, private
verification, global archive exclusion, archive evidence and consumer guarantees
remain in force. Derived read-generation tables cannot become authoritative intent.
