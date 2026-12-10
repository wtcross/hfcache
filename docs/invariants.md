# hfcache invariants

This is the living register of current system constraints. It collects the current contracts; the linked documents
retain their detailed validation rules, checkpoint tables, and operational
procedures. The [ADR index](adr/README.md) records why these boundaries exist.
Historical decisions do not override a later, explicitly superseding decision.

An invariant describes a guarantee or constraint, not a snapshot of a deployment
or an implementation preference. Filesystem guarantees apply at the observable
boundaries defined in [architecture §6–§7](architecture.md#6-filesystem-invariants),
including recoverable crash states; they do not claim that several independent
filesystem operations form one atomic operation.

## Using this register

Requirements retain stable identities. Detailed contracts define scope and
validation; ADR status/amendment links explain why a requirement changed.
An explicitly labelled conformance gap is not an enforced guarantee. Source and
meaningful verification links identify enforcement; a documentation entry alone
does not establish it.

Read only the affected areas:

| Area | Start here |
| --- | --- |
| Archive identity, NFS, initialization | [Identity and location](#identity-and-location) |
| Hub ingestion, publication, hashing, paths | [Snapshots and publication](#snapshots-and-publication) |
| Retention, deletion, repair | [Retention and repair](#retention-and-repair) |
| Journals, crash recovery, quarantine | [Transactions and recovery](#transactions-and-recovery) |
| Download overlap and resource admission | [Bounded synchronization](#bounded-synchronization) |
| Configuration, credentials, authorization | [Configuration and security](#configuration-and-security) |
| JSON, CLI, verification confidence | [Durable formats and reporting](#durable-formats-and-reporting) |
| Downstream copies and serving | [Consumer boundary](#consumer-boundary) |
| Indexed read model and freshness | [Indexed metadata observations](#indexed-metadata-observations) |
| Browser management | [Browser UI](#replacement-browser-ui-design) |
| Dependencies, tests, implementation model | [Framework and engineering](#framework-and-engineering) |

## Identity and location

- **`FS-01`, `FS-03`** — The versioned `.hfcache-root` sentinel identifies the
  archive. Its UUID must equal the exact target spec (legacy `storage.archive_id`); a mismatch is fatal and
  must never be ignored, regenerated, or repaired automatically.
- **`FS-02`** — Before mutation, prove that the archive root is an actual
  read/write NFS/NFSv4 mount distinct from its parent. A directory at the
  expected pathname is insufficient.
- **`FS-04`** — Staging and its publication destinations must share the archive
  filesystem; promotion must use an atomic rename rather than a cross-device
  copy. Explicit copy publication changes how files reach staging, not the
  atomic promotion requirement.
- **`FS-21`–`FS-23`** — Only the explicit initialization operation, through
  CLI `archive init` or the guarded REST configured-target resource, creates the
  sentinel and initial layout; never sync, recovery, startup, health or a timer.
  It refuses existing archive identity, unknown content and symlinks; only the
  documented empty, correctly owned and moded `published/` and application-owned interrupted-init
  states may be adopted or retried. The sentinel is written last and never
  rewritten. Existing archives are inspected, never reinitialized.
- **`AD-17`** — Exactly one host has archive write authority, enforced by the
  server's exact-host export. Mutation and verification share a local exclusive
  lock under `/run/hfcache`; there is no NFS lock or second writer host.

Any finer exclusion within the writer host must account for every effect,
including producers, cache maintenance, catalog merges and target custody.
Keep global exclusion for an unresolved effect. See the
[phase ownership contract](adr/decision-184.md) and [command inventory](archive-ownership.md).

Contract: [architecture §5–§7](architecture.md#5-filesystem-layout),
[CLI initialization and doctor](cli.md#archive-init), and
[deployment prerequisites](deployment-centos-stream-10.md).
Enforcement: [storage](../src/hfcache/storage.py),
[preflight](../src/hfcache/preflight.py),
[initialization](../src/hfcache/archive.py), and
[locking](../src/hfcache/locking.py).
Evidence: [preflight tests](../tests/unit/test_preflight.py),
[initialization tests](../tests/unit/test_archive_init.py),
[locking tests](../tests/unit/test_locking.py), and opt-in
[real-mount tests](../tests/system/test_live_mount.py).

maintenance routes transport enforcement: explicit confirmation/restatement of configured
root/UUID, writer capability and the disabled-by-default initialization-only
maintenance gate; see [decision 117](adr/decision-117.md),
[typed routes](../src/hfcache/api/maintenance.py) and
[HTTP initialization tests](../tests/unit/test_api_maintenance.py).
A request cannot choose a different archive, and disabling the gate after restart
refuses POST retries without hiding original operation observation.

## Snapshots and publication

- **`AD-01`–`AD-03`** — The archive unit is one complete model or dataset
  repository at one resolved, full immutable commit SHA. Resolution precedes
  download, and subsequent Hub calls use that SHA. First sync captures the
  first observed revision; later runs capture what they observe. Git history,
  skipped intermediate commits, external dataset payloads, and implicit
  transitive downloads are outside completeness (`NG-01`–`NG-05`, `NG-07`).
- **`AD-08`, `FS-13`** — Hub access and canonical-cache inspection use supported
  `huggingface_hub` APIs through the injectable adapter. No Hub/Git CLI
  subprocesses or cache-directory-name parsing may infer blob locations.
- **`AD-09`, `AD-10`** — The canonical Hub download cache is private operational
  state. The consumer product is a complete immutable tree of ordinary files
  and directories with the repository's relative paths, never cache symlinks.
- **`AD-11`** — Hardlink publication is the default. Copy publication requires
  explicit configuration and capacity admission; unavailable hardlinks must
  fail before download, never trigger a silent fallback. Published files must
  never be chmodded: they may share the cache inode. The staged tree root must
  receive its explicit published directory mode before promotion (§5.2).
- **`AD-18`, `FS-15`** — Every newly introduced unique physical object must be
  locally read and SHA-256 hashed before publication. Cross-run digest reuse
  requires current proof of the same physical inode and size as an already
  verified retained publication, with the reuse source recorded. Cache paths,
  mtimes, historical inode numbers, Git SHA-1s, ETags, and Xet identifiers are
  never substitutes for that proof.
- **`AD-18`, `FS-15`** — Within one ingestion operation, hardlink staging may
  carry a digest forward only after source and destination prove the exact
  `(device, inode, size)` observed by that operation's hash. Failed identity
  proof removes the unproven staging entry and prevents publication. This
  transient identity never becomes durable manifest/journal provenance;
  `hashed = true` still records the operation's own read. Copy mode hashes its
  distinct landed object and compares it with the ingestion digest.
- **`AD-15`, `FS-09`, `FS-15`** — Treat repository content as hostile data:
  never execute, import, unpickle, instantiate it, or enable `trust_remote_code`.
  Validate repository path grammar and containment before use, reject special
  files and escapes, and reject NFC/case-fold collisions. A cache symlink is
  acceptable only when it resolves to a regular file inside the operation's
  approved cache root; published files are ordinary files.
- **`FS-05`–`FS-07`** — Published instances and expected manifests are immutable.
  An instance may only be renamed away wholesale. Repair creates a new instance
  and manifest preserving the original expected path/size/digest set and the
  original manifest byte-for-byte; later observations never redefine evidence.
- **`FS-08`–`FS-11`** — References are versioned objects replaced by atomic
  rename after both their complete tree and manifest are durable. Per-SHA refs
  define the retained set; current names a retained SHA. Reference `tree` and
  `manifest` paths resolve relative to `published/`; other durable artifact
  paths resolve relative to the archive root.
- **`FS-16`, `AD-12`** — Manifests and references are authority; catalogs are
  derived, rebuildable indexes, never an independent archive authority. A local
  SQLite observation projection is permitted by [decision 167](adr/decision-167.md);
  no database or sidecars may reside on NFS.
  Historical tag snapshots have the narrow last-observed-label authority (`INV-018`); they cannot establish archive membership or integrity.

Contract: [architecture §3, §5.2–§7.3](architecture.md#3-architecture-decisions),
[schema path conventions](schemas.md#1-conventions), and
[security T-01–T-04](security.md#3-threats-and-controls).
Enforcement: [Hub adapter](../src/hfcache/hub.py),
[ingestion](../src/hfcache/sync.py), [hashing](../src/hfcache/hashing.py),
[paths](../src/hfcache/paths.py), and
[publication](../src/hfcache/publication.py).
Evidence: [Hub tests](../tests/unit/test_hub.py),
[path tests](../tests/unit/test_paths.py),
[publication identity/race tests](../tests/unit/test_publication.py), and
[complete-sync tests](../tests/unit/test_synchronize.py).
Metadata enforcement: [shared no-follow reader/budgets](../src/hfcache/metadata.py),
[query identity/confidence checks](../src/hfcache/services/queries.py), and
[read-boundary regressions](../tests/unit/test_query_boundary.py), metadata lifecycle.
History: `Hub access` (`45f1ccf`) established physical-object hashing;
`synchronization` (`92ebdba`) added same-operation hardlink identity proof.

## Retention and repair

- **`AD-04`, `AD-05`, `FS-20`** — Retention defaults to three unique SHAs;
  explicit five remains supported. Order is immutable publication generation,
  never a timestamp or a publication ID; current is protected from ordinary
  retention. Allocation considers retained manifests and pruned audit records,
  never reuses a generation for a different SHA, and permits crash-induced
  gaps. Reobserving or repairing a SHA preserves its original generation.
- **`AD-06`** — Upstream errors, disappearance, credential/gate revocation,
  disabled configuration, and configuration removal never delete retained
  content. Automatic retention follows successful new publication. Explicit
  `prune` may finish deferred retention or apply a lower configured limit;
  changing configuration alone does not prune. One prune invocation removes at
  most one eligible revision per repository, so lowering the limit may require
  repeated reviewed prune rounds.
- **`AD-07`** — Dependencies are detected only from known static metadata and
  recorded as warnings and manifest evidence. They are never implicitly
  downloaded. Warnings alone do not change exit `0`; dependency archiving
  requires explicit repository configuration.
- **`FS-14`** — Delete canonical Hub cache content only through supported cache
  APIs. The sole filesystem-deletion exception is an application-owned isolated
  repair cache, removed wholesale after its content is durable in publication.
  Published hardlinks preserve bytes even after canonical-cache deletion.
- **`TX-06`** — Prune's `prune_logically_committed` checkpoint is the deletion
  boundary: before it, restore tree, manifest, references, and catalog; at or
  after it, never republish and finish only audit/physical cleanup. Preserve
  byte-for-byte manifests plus reason records. Remove emptied SHA/namespace
  containers only with `rmdir`, preserving any remaining instance or entry.
- **`AD-20`** — Whole-repository purge requires explicit unmanaged selectors or
  `--all-unmanaged`, exactly one of dry-run/apply, and renewed scope validation
  under the writer lock. A configured repository is ineligible. Validate the
  entire shallow layout before mutation; unknown entries or grace-period
  repair instances refuse the repository. Each repository has its own prune
  transaction and the same commit boundary, and audit is never purged.
- **`AD-13`, `FS-07`** — Repair downloads the same immutable SHA into a fresh,
  isolated transaction cache; it must reproduce the original manifest and
  verify the landed replacement before switching any reference. It preserves
  generation, uses a new publication ID, and keeps the retired instance at its
  original locator for at least 168 hours. Post-grace evidence enters
  quarantine and is never automatically deleted. Recovery compares both
  original reference values and starts the configured grace after the final
  switch decision. Cleanup requires the original retirement evidence, an
  expired deadline and both reference and locator checks.

Generation allocation checks the repository's retained manifests, references
and paired prune or purge audit. A returning SHA keeps its generation even
after a whole purge. Earlier releases could assign a second generation to a
SHA or reuse a generation for another SHA. Conflicting or incomplete evidence
holds new publication in that repository for investigation. Existing consumer
references and audit remain available. Current may deliberately select an
older retained SHA. [AD-05](adr/ad-05.md).

Contract: [architecture retention, purge, and repair](architecture.md#74-prune-transaction),
[storage policy](configuration.md#4-storage), and
[prune/purge/audit schemas](schemas.md#8-prune-plan).
Enforcement: [retention](../src/hfcache/retention.py),
[purge](../src/hfcache/purge.py), [repair](../src/hfcache/repair.py), and
[generation allocation](../src/hfcache/publication.py).
Evidence: [retention tests](../tests/unit/test_retention.py),
[purge rollback/commit tests](../tests/unit/test_purge.py),
[crash tests](../tests/unit/test_crash_injection.py), and
[complete-sync tests](../tests/unit/test_synchronize.py).
History:  (`7370af2`) adds explicit purge;
`retention` (`ec3e630`) replaces the original fixed-five default. The schema-1
audit reason `sixth_unique_revision_published` remains its historical name for
exceeding the configured limit; it does not require retaining five.

maintenance routes transport enforcement retains one-round prune, unmanaged-only purge,
original-manifest repair and canonical-cache deletion through the
[typed maintenance routes](../src/hfcache/api/maintenance.py).
[Real HTTP/domain tests](../tests/unit/test_api_maintenance.py) and
[adversarial maintenance tests](../tests/unit/test_api_maintenance_adversarial.py)
cover fresh locked scope/proof and exact classified outcomes. Previews are keyed
control-state jobs and confer no deletion authority; retention remains unchanged.

## Transactions and recovery

- **`AD-14`, `FS-17`, `TX-01`, `TX-02`** — Normal archive mutation opens a
  durable transaction journal before its first mutation. Append a checkpoint
  only after the named operation is durable. Journals describe filesystem
  facts, never instructions to replay. The resolved-quarantine exception below
  reuses existing terminal journals and creates no new one. `INV-018` separately
  permits independently atomic supplemental records and their approved namespace
  creation after initialized preflight; no existing transaction is exempted.
- **`TX-03`–`TX-05`** — Checkpoints are append-only, consecutively sequenced,
  and supported by re-observable evidence. Each state-changing step has its
  own atomic boundary; no ordering between separate renames is assumed.
  Recovery validates the evidence and is idempotent.
  The exact successful committed schema-1 prune sequence from before2026-07-27
  remains valid resolved history without the later containers_removed boundary,
  only with null error and completion at/after its last checkpoint. No replay or
  deletion authority follows. Open/failed/needs-operator/other unknown or missing
  sequences and new-writer cleanup requirements remain unchanged (decision166).
- **`TX-06`, `AD-16`, `FS-19`** — Prefer reportable over-retention to losing
  content. Unknown files, unsupported state, impossible checkpoint sequences,
  inconsistent evidence, and ambiguous targets must be reported and preserved,
  never guessed at, rewritten, or deleted. A recovery refusal leaves an
  operator-visible reason and stops the mutating command before Hub contact.
- **`TX-07`** — A mutating command reconciles unfinished journals under its own
  exclusive lock before Hub contact or its new archive work. A sync excludes
  its own active run journal. Resolved journals need no replay; a
  `needs_operator` journal remains unresolved. Quarantine cleanup and supplemental
  refresh instead refuse unfinished work without recovering unrelated transactions.
- **`FS-18`** — Acting on stale transaction artifacts requires a recognized
  transaction-ID name, its journal, and the configured minimum age. Age alone
  never grants deletion authority. The sole early-recovery exception is the
  supervised cancellation in architecture §7.8.2: confirmed writer termination,
  the exclusive lock, exact reviewed run/journal evidence, and empty
  `staging_created`-only staging permit an explicitly scoped zero-hour recovery
  plan. The configured automatic age policy remains intact.
  For API-backed execution, prove termination of the actual operation/executor;
  a stopped observer/client service, vanished PID or free lock alone is not that
  proof (decision 115). The supervised exception is not a cancellation endpoint.
- **`TX-01` exception, `FS-19`** — Explicit quarantine cleanup is limited to
  selected transaction IDs whose completed failed publication and matching
  committed recovery journal prove abandoned pre-publication staging. Validate
  the complete requested batch before removing anything; apply holds the lock
  and preflight guards, and revalidates each deletion. Empty directories need
  no replacement bytes; every file removed must match both the current
  retained manifest and freshly hashed retained content. Unlink only proven
  files, then `rmdir` empty directories. A crash leaves a reprovable subset.
- **`AD-16`, `FS-19`** — Quarantine cleanup must preserve repair evidence,
  unvalidated publication trees, symlinks, special files, and unexplained
  entries. Selected authority journals require full checkpoint validation;
  unrelated completed legacy journals need not match today's checkpoint
  sequence and cannot supply deletion authority. Unreadable or unsupported
  journal records and unfinished work still refuse cleanup. Original journals
  and retained publications remain unchanged; there is no implicit all-entry
  selector or scheduled quarantine deletion.

Contract: [architecture §7](architecture.md#7-transaction-and-crash-recovery-boundaries),
[recovery runbook](recovery.md), and
[CLI quarantine](cli.md#quarantine).
Enforcement: [transactions](../src/hfcache/transactions.py),
[recovery](../src/hfcache/recovery.py), and
[quarantine](../src/hfcache/quarantine.py).
Evidence: [checkpoint-contract tests](../tests/unit/test_transactions.py),
[recovery planning tests](../tests/unit/test_recovery_planning.py),
[crash injection](../tests/unit/test_crash_injection.py), and
[quarantine proof/race tests](../tests/unit/test_quarantine.py).
History: `quarantine cleanup` (`1ad4181`), `quarantine cleanup` (`7b5e4e2`), and
`quarantine cleanup` (`c2b52ff`) define the narrow cleanup and cancellation exceptions.

maintenance routes's [maintenance transport](../src/hfcache/api/maintenance.py) calls these
same services; it accepts no executable preview/plan. Queued work revalidates the
admitted fingerprint under lock, and each apply reconstructs current scope and
proof. [HTTP/domain](../tests/unit/test_api_maintenance.py) and
[adversarial tests](../tests/unit/test_api_maintenance_adversarial.py) cover stale
scope, ambiguous/altered evidence, original audits and lost observations;
[decision 117](adr/decision-117.md). No new checkpoint or deletion authority.

## Bounded synchronization

- **`AD-19`** — Continuation-enabled sync resolves and estimates its selected
  queue and admits aggregate download plus copy-publication capacity before the
  first transfer. One background producer may overlap later downloads with
  foreground hashing/publication; only one repository transfer is active.
  `sync.max_workers` is that transfer's file-worker budget, never a multiplier
  for concurrent repository transfers.
- **`AD-19`** — Publication, generation assignment, results, and error selection
  remain deterministic in configuration order. Strict stop-on-error sync stays
  serial. No worker may outlive the whole-run archive lock: unexpected
  foreground failure cancels unstarted work and joins the active transfer.
- **`AD-19`** — Serialize Hub cache mutation with retention's whole-cache scan;
  defer queue-ahead retention until all downloaded snapshots are consumed.
  Every transfer rechecks capacity before starting. Copy staging rechecks and
  holds the allocation guard while it writes; hardlink staging needs no copy
  allocation pause. Queued publications use ordinary independent journals,
  never a new queue-wide durable commit point. The preparation grant binds the
  target, repository, SHA and transaction. Only the owner publishes or performs
  maintenance. A duplicate journal identity preserves the existing evidence.

Contract: [AD-19](architecture.md#ad-19--download-ahead-with-one-bounded-producer),
[worker settings](configuration.md#5-sync-verification-repair), and
[resource controls T-11](security.md#t-11--resource-exhaustion-turns-into-data-loss).
Enforcement: [sync producer/admission](../src/hfcache/sync.py) and
[Hub cache guard](../src/hfcache/hub.py).
Evidence: [queue, interruption, strict-mode, and capacity tests](../tests/unit/test_synchronize.py).
History: `synchronization` (`54e4671`), decision 94.

## Configuration and security

- **`INV-001` — Configuration is explicit, strict, and immutable.** Require
  schema version 1, reject unknown keys and coercions, normalize absolute
  filesystem paths, and reject invalid or duplicate repository identities
  before locks, network, or mutation. `config validate` uses the same
  validation and changes nothing. Keep archive policy, restart-only server
  transport/auth and independent client settings in separate schemas. A server freezes
  freshly validated archive snapshots per request/admission and pins root/UUID
  to startup authority; it never hot-switches archives (decision 112).
  Client configuration has independent required integer schema 1 and explicit
  endpoint-group/source precedence; it loads no archive policy (decision 118). Pure
  candidate syntax assessment is separate from authority compatibility; no request
  can redirect installed credentials through candidate endpoint/source changes
  (decisions 116/119). Valid incompatible syntax remains valid; unavailable installed
  policy gives unknown compatibility, never permission to plan. See
  [configuration §1–§2, §6](configuration.md#1-validation-rules-that-apply-to-every-field).
  [Decision153](adr/decision-153.md) adds nonsecret managed configuration reads,
  full-byte HMAC concurrency and privately reconstructed exact validation/preview.
  Hidden authority is preserved; empty scope is an explicit no-Hub assessment.
  [Decision154](adr/decision-154.md) requires the original persistent configuration
  flock, exact-byte base/candidate checks, successful bound preview, durable
  private predecessor/outcome evidence and exact installed confirmation. Unknown
  effects are observed through their original handles without replay, rollback
  or uncertain cleanup. The narrow host writer adds no archive/credential authority.
  Structured browser editing keeps one RAM-only supported projection and exact-base
  local intent diff. Every edit or stale base retires validation/preview readiness;
  Manual reload requires a generation-bound dirty-draft decision, retains original
  base/intent/raw forms through pending or failed same-authority reads, and replaces
  them atomically only after successful decoding, including same-base responses.
  Confirmed reload retires readiness; authentication invalidation still clears
  private evidence. Protected values and raw TOML never become browser replacement
  inputs. Existing configuration-read/write grants stand independently of
  host-status read.
- **`INV-002` — Credentials have only explicit sources and never become
  evidence.** Accept only an explicit token file or systemd credential, with
  the documented precedence and file validation. Disable ambient discovery;
  every Hub call passes an explicit token or `False`, never `None`. Missing
  optional credentials permit anonymous access; installed unusable credentials
  fail. That anonymous fallback applies to Hub policy; API writer authentication
  is required and an unprovisioned optional API reader grants no capability.
  API and Hub credentials are distinct explicit sources, never ambient reuse.
  Decisions [140](adr/decision-140.md)/[146](adr/decision-146.md) add an optional
  protected Basic human provider with stable internal subject, exact-profile
  Argon2id verification, separate two-active/eight-waiting work and a global
  30-failure/reservation sliding 60-second bound. Configured unusable sources fail
  startup; failed passwords never become global redaction literals. Basic has
  no MCP authority or implicit host capability; ordinary bearers gain no admin
  grants. Authentication source evidence is separate from installed acceptance.
  The rootless client mounts API-only Podman `hfcache.api`
  inside its finite client; no host ImportCredential applies. Native named
  systemd credentials remain a separate supported source.
  [Decision152](adr/decision-152.md) accepts one root:root0440 alternative with
  the exact read-only five-entry effective-UID ACL, descriptor-pinned ACL and
  metadata rechecks, and no added source discovery or permission grant;
  parent traversal uses no-follow `O_PATH` directory handles without directory
  reads or listings; the credential leaf retains its readable checked descriptor.
  Selected-authority credential stamps and cross-role inode comparisons use the
  same parent traversal.
  Provision parent search, leaf read and selected-role SELinux access
  independently; authentication changes no ACL, ownership or sandbox.
  Hub authority stays
  daemon-side and the page never handles a bearer.
  A reader resolves only its selected protected API file/named systemd source;
  no Hub/netrc/ambient token or anonymous fallback after source failure.
  The server's explicit Hub file is a trusted startup option, never request input;
  candidate validation resolves no credential. Candidate planning rechecks all six
  installed authority fields after queue waiting before using installed credentials,
  including credential name excluded from the policy fingerprint (decision 119). Repair audit reasons
  redact registered credential values after credential resolution and before
  durable domain writing (decision 117).
  Never emit secrets in configuration errors, logs, manifests, journals,
  reports, operation state or fingerprints. Register exact resolved opaque credentials before
  use; sanitize nested diagnostic contexts and exception/public output as well
  as recognized token shapes (decision 111). See [configuration §7, §9](configuration.md#7-credentials)
  and [security T-07](security.md#t-07--a-token-leaks).
- **`AD-21`** — Only `hub.token_mode = "required"` enables private/gated
  repository scope, and a credential must resolve before any Hub request.
  Disabled and optional modes remain public-only even with a token. Every
  consumer of the single publication export must be authorized for every
  archived repository; there is no per-repository ACL promise. Revocation
  stops future fetches and does not delete retained content. `NG-06` is retired.
- **`INV-003` — Transport, host, and export boundaries remain enforced.** Hub
  endpoints require HTTPS and TLS verification. Archive services run as the
  unprivileged service identity with locked release dependencies; consumer
  writes are denied by a server-side read-only export. SELinux stays enforcing
  and systemd hardening must not be weakened to make a test or operation pass.
  Management off-host access requires verified TLS or an explicitly trusted
  local TLS proxy, and Unix-socket access still authenticates.
  Only supported actual Uvicorn Unix transport scope may use native unprefixed
  REST paths when TCP has a public prefix. Per-request links/schema views cannot
  mutate global prefix/cache state or trust forwarded-prefix authority; TCP keeps
  configured prefix/TLS/proxy/Host/Origin checks (decision 123).
  Native scope requires both `client=None` and corroborating absolute Unix-path/
  None-port `server` evidence; peer absence on socket error cannot bypass prefix
  or proxy-TLS checks. Missing/malformed local evidence fails closed.
  See [security §2–§5](security.md#2-trust-boundaries),
  [deployment](deployment-centos-stream-10.md), and
  [deployment prerequisites](deployment-centos-stream-10.md).
  scheduled observation packages no-IP/offline and credential-source masking around the actual
  private verifier; the AF_UNIX scheduled client uses API credentials separately.
  Custom source locations require explicit masks/probes, and repository unit/
  activation tests do not establish installed cgroup/SELinux/NFS enforcement.
  Packaged enforcement: [actual API service](../packaging/systemd/hfcache-api.service),
  [private worker service](../packaging/systemd/hfcache-verification.service),
  [executor-aware probe](../scripts/check-hardening.sh) and
  [probe implementation](../scripts/hardening-probe.py).
  Evidence: [unit contracts](../tests/unit/test_systemd_units.py) and
  [probe fixtures](../tests/unit/test_hardening_probe.py), decision
  [121](adr/decision-121.md); installed acceptance remains separate.
  **Guarded deployment ([decision 126](adr/decision-126.md)).**
  The guarded-readonly profile requires a persistent client read-only NAS guard,
  blocked legacy writers, disabled calendars and actual-executor/local-flock
  quiescence proof. It permits no NAS content/metadata writes or relabel/chown/
  copyup. Manual writes require the separately protected transition below.
  Disposable/container checks cannot establish real-storage enforcement.
  **rootless runtime profile (2026-10-18, [decision 127](adr/decision-127.md)).**
  Explicit rootless user services and a system target bridge use Caddy/one API/
  isolated FD3 worker and container clients. Immutable never-pull/no-replace/
  no-init/no-auto-remove persistent-role commands, infinite non-killing drain and actual libpod
  cgroup/peer/secret proof preserve unknown execution. No rootful/privileged/
  label-disable/control-socket fallback; shared original local lock and read-only
  NAS/policy-directory boundaries remain for the default guarded profile.
  [Decision 165](adr/decision-165.md) accepts a separately protected manual-writer
  mode for fixed API/worker archive writes, dedicated confined writer domains,
  unchanged helper/observer neverallows and a still-read-only installation window.
  Caddy retains its existing container domain and distinct MCS range; one directed
  Unix-stream connect permission to the writer type enables the fixed mounted API
  socket. This type-wide permission grants no archive visibility or peer I/O;
  original parent/inode, DAC, mounts and API authentication remain mandatory.
  Runtime/index/helper/mount/guard facts must agree; unknown facts refuse. Mount
  proof includes the rootless keeper and actual payload VFS access, not merely
  host/superblock state or an intended rw bind. A stale namespace requires the
  reviewed fully drained handoff with original lock/state preservation. Schema2
  siblings bind an exact version-mode release_id without changing package/UI
  version or image bytes. Protected staging and selection retain the original
  noncreating flock and fresh NFS-ro executor/helper/cgroup/libpod drain. The
  companion preserves its independently provisioned label and service ownership;
  normal startup never creates missing disposition authority. Actual NFS and
  unattended-boot validation are independent requirements; a disposable
  container fixture with no NAS cannot establish either.
  Finite stateless observer containers alone may auto-remove without canceling
  server execution or discarding receipts/handles. Exact protected execution
  bindings through current select one physical helper/profile/image/config tree;
  missing/copied/drifted bindings refuse, never a disconnected runtime copy.
  Effective manager fragments/drop-ins must be inspected after both-manager reload
  before activation. Enforcement: [fixed helper](../scripts/container-service.py),
  [protected installer](../scripts/install-container-release.py),
  [runtime tests](../tests/unit/test_container_service.py) and
  [selection/rollback tests](../tests/unit/test_container_release_installer.py).
  host read-only guard pins the readonly boot guard/helper outside current, with host
  /proc/1/mountinfo proof before READY and lifetime original-flock ownership.
  A private sandbox's read-only view cannot prove the host mount; the guard is
  not continuous monitoring. Bridge readiness dependency/no user-default app
  autostart and nontruncating boot files preserve the controlled holder transfer.
  Enforcement: [fixed host guard](../scripts/hold-readonly-guard.py) and
  [guard/unit/tmpfiles tests](../tests/unit/test_readonly_guard.py); actual host
  readiness/lock transfer is separately recorded in host read-only guard.
  **Worker listener ownership ([decision 128](adr/decision-128.md)).**
  rootless PID1 startup explicitly creates its own private socket after rejecting
  inherited activation/FDs before resources. Instance/pinned-parent/created-inode
  ownership lasts through joined shutdown and exact cleanup; existing/replaced
  paths remain. Owned socket/archive lexical disjointness and mountinfo-only
  local-filesystem proof precede parent traversal/bind, with no realpath/NAS stat.
  Worker writable private directory/API read-only view and real
  container-proxied READY change no SELinux/seccomp/credential authority. Native
  FD3 activation stays strict. API-to-worker connectivity and real NAS workload
  enforcement require independent checks. Rollback to 0.2.0 retains its
  rootless worker-connection limitation.
  [Decision 148](adr/decision-148.md) separates explicitly configured socket-node
  ownership from the listener creator's kernel peer UID. Both exact checks remain
  mandatory; omitted owner configuration preserves the previous resolved-peer
  ownership rule. Native service-owned nodes and root-manager listener credentials
  do not identify the actual accepting worker and grant no fallback authority.
  See [deployment guide](deployment-centos-stream-10.md).
  Enforcement/evidence: [owned listener](../src/hfcache/verification_listener.py),
  [bootstrap](../src/hfcache/verification_worker.py) and
  [kernel/cleanup tests](../tests/unit/test_verification_listener.py).
- **`INV-004` — Capacity admission includes publication cost and reserve.**
  Require free capacity beyond estimated download bytes, explicit copy-mode
  publication bytes, and the greater of the GiB and percentage reserves.
  Fail closed before starting an unaffordable transfer. Advisory local Xet
  cache limits warn; they are not a filesystem reservation or deletion license.
  See [configuration §4](configuration.md#4-storage) and
  [CLI plan](cli.md#plan).

Enforcement: [configuration](../src/hfcache/config.py),
[credentials](../src/hfcache/credentials.py), [Hub policy](../src/hfcache/hub.py),
[shared redaction](../src/hfcache/redaction.py), [logging](../src/hfcache/logging.py), and
[capacity/preflight](../src/hfcache/preflight.py).
Evidence: [configuration tests](../tests/unit/test_config.py),
[credential tests](../tests/unit/test_credentials.py),
[Hub tests](../tests/unit/test_hub.py),
[redaction tests](../tests/unit/test_logging.py),
[opaque-token and exception tests](../tests/unit/test_execution_isolation.py), and
[preflight tests](../tests/unit/test_preflight.py).
Off-host export enforcement and installed host hardening require the documented
operator acceptance checks; unit tests cannot prove those deployment facts.
History: `Hub access` (`c082f87`), decision 98, supersedes public-only scope.
server authentication enforcement: [server configuration and policy snapshots](../src/hfcache/server_config.py),
[protected API credentials and fixed capabilities](../src/hfcache/api/auth.py),
[optional FastAPI adapter](../src/hfcache/api/security.py),
[configuration/reload tests](../tests/unit/test_server_config.py), and
[adversarial credential/capability tests](../tests/unit/test_server_auth_adversarial.py).
command routes command/authority enforcement: [typed DTOs](../src/hfcache/api/command_models.py),
[shared-service route adapters](../src/hfcache/api/commands.py),
[pure candidate assessment](../src/hfcache/services/candidates.py),
[model/authority tests](../tests/unit/test_command_models.py),
[HTTP/domain tests](../tests/unit/test_api_commands.py), and
[adversarial command tests](../tests/unit/test_api_command_adversarial.py).
Decisions [112](adr/decision-112.md)/[116](adr/decision-116.md) distinguish runtime
route enforcement from installed host acceptance.

## Durable formats and reporting

- **`INV-005` — Durable formats are versioned, deterministic, and atomic.**
  Use the shared JSON serializer: UTF-8, sorted keys, documented array order,
  two-space durable indentation, one trailing newline, UTC microsecond `Z`
  timestamps, lowercase digests, full lowercase SHAs, explicit nulls, and
  logical byte counts. Write a temporary sibling, fsync it, rename, then fsync
  the parent. Reject unsupported versions instead of guessing. Strict models
  reject unknown fields; the journal reader separately preserves unknown
  top-level fields across rewrites (decision 20). Preservation alone grants no
  recovery/deletion authority. See [schemas §1, §10–§11](schemas.md#1-conventions).
  operation control state's independent local receipt/event/reference version rejects missing,
  noninteger, duplicate-key and unsupported state; it does not widen archive
  formats. Receipt/result updates use the same durable serializer and fsync
  boundary. See [schemas §13](schemas.md#13-service-private-operation-control-state).
- **`INV-006` — CLI output and failure classification are stable contracts.**
  `--json` emits exactly one schema-1 envelope on stdout, including failures;
  stderr is display/event output. Quiet preserves warnings/errors and mandatory
  safety handles, including with JSON. Ordinary live events require both output
  streams to be terminals; gap diagnostics remain visible. No-color applies to
  help and human rendering through per-invocation controls.
  Error classes, stable taxonomy codes, and
  exit priority must agree. Warnings alone keep exit `0`; any failed repository
  makes the aggregate run fail. `success` carries no warnings,
  `success_with_warnings` requires them, and `failed` may retain earlier
  warnings alongside its errors. See [CLI §3–§6](cli.md#3-exit-codes) and
  [run reports](schemas.md#6-run-report).
  Execution correlation is context-scoped, captured when emitted and explicitly
  copied into workers; server request/operation IDs cannot replace domain
  run/journal identities. Daemon logger configuration is startup-only.
  Durable `invocation_mode` describes the execution host, not timer or submitter
  origin; API receipts record the authenticated credential-class submitter
  separately (decisions 111/114), without claiming individual user attribution.
  The foreground `serve` bootstrap is a narrow exception: normal daemon
  execution has no terminal success Envelope/stdout, while classified startup
  failures preserve the schema-1 error Envelope under `--json` (decision 113).
  The command service's 202 is admission only; exact result retrieval preserves the shared
  terminal Envelope, including partial failure and domain exit priority.
  The CLI preserves exact server Envelope identity/timestamps in JSON for remote
  reads and completed jobs; human rendering summarizes classified results. Page joins keep the first server invocation metadata,
  include all rows under finite bounds and refuse inconsistent publication evidence.
  CLI observation defaults jobs to classified terminal output, preserving the
  exact stored Envelope in JSON/results. Explicit detach is a
  separately identified schema-1 `operation_admission`, without a fabricated
  command outcome/exit. Show/lookup keep exact server metadata Envelopes.
  Mandatory validated key/accepted-ID safety messages stay on stderr even quiet;
  bounded sanitized event progress never fragments stdout. Observation under small server page/retention caps uses omitted adaptive event
  limits and complete retained-page draining share the same absolute deadline;
  each drain's final empty page counts toward max_pages. Explicit integer limits
  retain their meaning. [Real CLI socket/private-worker integration](../tests/unit/test_interface_integration.py)
  proves exact terminal results and roles without changing admitted identity.
  Client-only no-confirm
  init refusal uses local metadata plus successful inspection evidence; failed
  inspection remains exact server evidence. See [decision 120](adr/decision-120.md).
  Authenticated client-authority presentation preserves exact failed server
  Envelopes rather than renaming their command/result. Successful metadata uses
  a strict nonsecret allowlist; derived hashes/identifiers that collide with a
  registered credential refuse safely before output. A local authority comparison
  cannot replace domain result identity or turn unknown archive UUID into proof.
- **`INV-007` — Verification reports evidence without rewriting it.** Verify
  the complete path set, sizes, and local SHA-256 bytes; an integrity finding
  exits `40`, preserves content/expectations, and never performs repair or
  prune. Except for the native scoped path in decision 184, all non-estimate
  modes acquire the common lock, prove storage safety, then resolve targets,
  hash, persist the report and read/merge/write the catalog before releasing it
  (decision 110). A scoped native verifier samples the target catalog version,
  hashes under its preparation ownership, rebuilds the report and catalog, then
  acquires the target commit range to recheck that sample and write both. A
  stale sample must resample without writing either artifact. Atomic replacement
  does not serialize merges. Shared verification constructs no Hub
  client/credential and changes no
  process-wide offline environment. Verification uses no Hub download.
  Estimates do no hashing and confer
  no verification confidence. Confidence belongs to the exact
  `(type, repository, SHA, publication ID)` instance; absent/unreadable derived
  state or a null publication ID must never raise confidence. Outstanding
  failures survive runs that do not recheck them and clear only through their
  documented successful verification, completed repair, or retention/removal
  rules. See [CLI verify](cli.md#verify) and
  [verification catalog](schemas.md#52-catalogverificationjson).

Enforcement: [models/serialization](../src/hfcache/models.py),
[atomic storage](../src/hfcache/storage.py),
[journal preservation](../src/hfcache/transactions.py),
[reporting](../src/hfcache/reporting.py),
[verification](../src/hfcache/verification.py), and
[command ownership](../src/hfcache/services/commands.py).
Evidence: [golden formats](../tests/fixtures/schemas),
[model tests](../tests/unit/test_models.py),
[journal tests](../tests/unit/test_transactions.py),
[CLI tests](../tests/unit/test_cli.py),
[verification tests](../tests/unit/test_verification.py), and
[verification lock/interleaving tests](../tests/unit/test_command_locking.py).
Correlation/diagnostic enforcement: [execution context](../src/hfcache/services/context.py),
[event capture and copied workers](../src/hfcache/logging.py),
[sync producer](../src/hfcache/sync.py), and
[isolation tests](../tests/unit/test_execution_isolation.py).
Durable shape, enum and field-combination changes require the previous-binary
compatibility drill and documented rollback constraints in the
[deployment guide](deployment-centos-stream-10.md#rollback-compatibility);
schema version 1 is not a
blanket claim that old binaries accept every later widening.
operation control state control-state enforcement: [receipt models/store](../src/hfcache/api/operations.py),
[golden operation fixtures](../tests/fixtures/schemas/operation-receipt.json),
[lifecycle/idempotency/result tests](../tests/unit/test_operations.py), and
[fault/concurrent admission/retention tests](../tests/unit/test_operation_store_adversarial.py).
Previous-binary compatibility is a separate assessment from schema equality.

## Consumer boundary

- **`FS-12`** — Read one current reference once per copy attempt and copy the
  exact instance it names. Never reread the reference mid-copy and splice
  instances. A vanished or invalid instance is a visible retryable failure;
  restart from a newly read reference rather than accept partial content.
- **`INV-008` — Promotion follows complete local verification.** Resolve ref
  locators relative to the mounted `published/`, validate containment and
  identity, and check both missing/extra paths, sizes, and SHA-256. Assemble in
  temporary local storage and rename only after verification. Consumers mount
  only the read-only publication export and never use it as `HF_HOME` or
  `HF_HUB_CACHE`. See [consumer contract](consumers.md#2-the-contract-in-one-paragraph)
  and [independent implementations](consumers.md#7-doing-it-without-the-helper).
  curated metadata tools discovery retains exact publication IDs and locator bases; partial
  manifest/report pages are explicit projections, never complete durable records.
  Reconstruct all selected collections and validate before consumer verification;
  a vanished requested instance refuses instead of substituting a new current.
  See [MCP metadata tools](mcp.md#available-tools), decision 125.
- **`INV-009` — Copying and serving promotion have separate ownership.** The
  consumer copy identity writes only a new, non-existent destination under
  `<model>/revisions/`; root owns the model root and the serving pointer.
  The helper must never target a live serving path. The launcher serves the
  explicitly named verified directory through read-only, SELinux-labelled
  model/config container mounts. Capacity checks do not promise reserved
  blocks. See [consumer setup and serving](consumers.md#3-copying-a-revision),
  decisions 99–100.

Enforcement and evidence: [copy helper](../examples/copy-revision.py),
[model-store setup](../scripts/setup-hfcache-consumer-model-store.sh),
[serving launcher](../scripts/consumer-serve-hfcache-model.sh),
[model-store tests](../tests/unit/test_consumer_model_store_script.py), and
[launcher tests](../tests/unit/test_consumer_serve_script.py).
The [consumer runbook](consumers.md) records the helper's copy/corruption/retry
acceptance evidence; it is an example consumer, not an application dependency.

## Retired browser requirements

The obsolete interface-only `CP-01`–`CP-14` requirements are retired under
[decision 161](adr/decision-161.md). Current browser authentication, permission,
configuration and recovery guarantees are defined by `INV-019`–`INV-022` below
and their detailed application/host contracts. Requirement identifiers are not
reused. Removing obsolete source does not relax shared host safeguards.

## Framework and engineering

- **`INV-017` — Diagnostics require explicit authority and honest evidence.**
  Import/help/default/dry-run never contact managers, credentials, archive or
  network. A disposable workload proves target, UUID, filesystem, ownership and
  existing local lock before writes, revalidates under lock, and confines archive writes
  to its owned health child. Preserve unexplained or substituted entries.
  Production and guarded/read-only targets refuse archive-write probes.
  Never mutate real host settings as a denial test. Expected action refusals,
  missing prerequisites and installed control attribution are distinct results.
  Enforcement: [probe](../scripts/hardening-probe.py) and
  [fixture tests](../tests/unit/test_hardening_probe.py);
  rationale: [decision 131](adr/decision-131.md).
- **`FW-01`, `FW-02`** — Use ordinary deterministic Python functions and typed
  append-only records. Journals are recovery evidence, never an orchestration
  engine. No workflow/DAG/actor/task/agent framework or mutable archive database.
- **`FW-03`, `FW-04`** — Runtime dependencies are `huggingface-hub`, `pydantic`,
  `typer`, the resolved Hub client's required transfer backend, and the direct
  base HTTPX/HTTPCore client; FastAPI/Uvicorn are optional `server` dependencies
  (decision 112, implementing the decision 108 exception). Use the
  standard library for TOML, JSON, hashing, filesystem work, locking, and
  logging. An addition needs a recorded material correctness argument, not
  convenience or fewer lines.
  [Decision 140](adr/decision-140.md) records the correctness case for a
  maintained Argon2id verifier; [decision146](adr/decision-146.md) implements it
  using the direct optional-server `cryptography` dependency. The base reader
  remains independent. [Decision 143](adr/decision-143.md) preserves Node as
  build-only and base Python wheel/reader independence.
- **`INV-010` — Safety checks and evidence survive routine execution.** Source
  safety checks raise exceptions and never depend on removable assertions.
  Default tests stay offline/hermetic and strip ambient credentials; Hub tests
  use injectable deterministic fakes. Live Hub/off-host network and real NFS tests
  are opt-in; actual disposable Unix/loopback TCP/TLS tests run in the default gate.
  The default gate builds and smoke-installs locked base/server/server+MCP wheels;
  additional build-marker tests remain opt-in. The quality gate is
  `scripts/check.sh`; durable-format fixtures and checkpoint-contract tests
  remain synchronized with their contracts.

Contract: [framework boundary](architecture.md#8-framework-boundary),
[development and validation](development.md).
Enforcement and evidence: [dependency/tool configuration](../pyproject.toml),
[locked dependencies](../uv.lock), [gate](../scripts/check.sh),
[test isolation](../tests/conftest.py),
[failure matrix](../tests/unit/test_failure_matrix.py), and
[checkpoint tests](../tests/unit/test_transactions.py).

## Remote management

Authenticated REST uses typed query/command services, bounded receipt-backed
execution and a separate private verifier. Public CLI and browser clients retain
server authority and finite observation. Optional MCP exposes exactly fourteen read
tools with no execution capability. [API](api.md), [server](server.md), [MCP](mcp.md)
define current behavior. The [deployment guide](deployment-centos-stream-10.md)
defines checks that must validate actual installed enforcement.

- **`INV-012` — Adapters share one domain implementation.** HTTP/MCP
  adapters call typed services, never Typer/public CLI callbacks or each other's
  adapter callbacks. Operational CLI uses the independent typed HTTP client.
  Remote access
  changes no FS/TX, whole-archive authorization, or publication locator rule.
  Query enforcement: [shared services](../src/hfcache/services/queries.py),
  introduced by shared queries; command enforcement:
  [guarded services](../src/hfcache/services/commands.py), introduced by guarded command services.
  Metadata transport enforcement: [read application](../src/hfcache/api/app.py),
  metadata lifecycle. command routes [command adapters](../src/hfcache/api/commands.py) retain shared
  sync ordering, reconciliation, capacity, continuation, producer joins and exact
  verification delegation, covered by [HTTP/domain tests](../tests/unit/test_api_commands.py).
  independent REST client supplies the independent typed client/configuration and API-backed reader CLI migrates
  read CLI/candidates. CLI operation observation's operational CLI uses pure request types and typed
  HTTP only, with no direct mutation backend imports or local fallback. curated metadata tools
  uses the same validated metadata readers through explicit narrow adapters;
  no REST writer route is converted into an MCP tool.
- **`INV-013` — Authenticate and bound every management boundary.** Distinct
  REST writer/reader and MCP reader credentials; no cross-interface credential
  acceptance, ambient discovery, token disclosure, or unbounded requests.
  Off-host access verifies TLS. Enforcement uses the server registry, typed client and optional MCP boundary.
  server authentication supplies strict server configuration, explicit credential validation,
  fixed REST principals/capabilities and the optional FastAPI bearer adapter.
  metadata lifecycle now authenticates metadata routes, unknown paths/methods, docs and
  schema before routing/body validation, with strict Host/Origin/proxy/prefix,
  request/response/work limits and sanitized typed errors. Cursor pages bind
  filters/policy and row contents; changed rows fail continuation rather than
  silently skipping them. Shared read budgets and a pool lease cover active
  streams until completion/disconnect. Exact published-relative reference
  locators do not become HTTP artifact paths. command routes command POSTs authenticate
  before receiving a body, authorize static writer routes before reading it and
  mixed capability before DTO validation. Explicit JSON/media/encoding/depth and
  byte limits cover chunked inputs; unknown paths/credential overrides cannot
  become execution authority. maintenance routes extends the same boundary to explicit
  maintenance routes and gates initialization before body reception. API-backed reader CLI
  candidate presence requires writer capability before DTO validation; only bounded
  TOML content, not server paths/credentials, can be submitted. optional MCP transport adds its
separate protected verifier only after REST acceptance. independent REST client's independent client uses explicit API
  sources, verified TLS/Unix transport, no redirect/ambient proxy forwarding and
  finite response/page/read-retry/poll budgets with strict identity/version checks.
  It never falls back to archive filesystem access or starts a daemon.
  Enforcement/evidence: [boundary/resources](../src/hfcache/api/app.py),
  [pool/instance lock](../src/hfcache/api/lifecycle.py),
  [single Unix/TCP bootstrap](../src/hfcache/server.py),
  [wire/read tests](../tests/unit/test_api_reads.py),
  [adversarial HTTP tests](../tests/unit/test_api_adversarial.py), and
  [ephemeral TLS/socket tests](../tests/unit/test_server_bootstrap.py);
  [typed command/adversarial tests](../tests/unit/test_api_command_adversarial.py);
  decisions [113](adr/decision-113.md)/[116](adr/decision-116.md).
  This is no production deployment proof.
  Optional Basic preserves public `rest-writer`/read+write and strict legacy
  schemas while retaining internal method, stable subject and separate admin
  grants. Configured Basic's cheap header/query/content-length bounds and TLS proof
  may precede expensive verification; missing/bearer credentials preserve their
  authentication-before-limits precedence. Ordinary errors and exact Origin/JSON/
  `X-Hfcache-Request:1` checks for every non-GET/HEAD Basic method follow successful
  authentication before body reception. Actual loopback/native Unix exceptions
  need transport evidence, never caller headers. Capacity/throttling returns
  HFAPI021/429/20 without domain admission; cancellation/shutdown retain actual
  hash ownership until exact workers join. Source enforcement:
  [provider](../src/hfcache/api/basic.py), [boundary tests](../tests/unit/test_web_basic_boundary.py),
  [pool tests](../tests/unit/test_web_basic_pool.py), decision146.
  REST acceptance corroborates trusted native Unix scope using both peer/local address
  evidence; prefix and proxy-TLS exceptions share that predicate, without header
  authority or global prefix/cache mutation. Enforcement/evidence:
  [HTTP boundary](../src/hfcache/api/app.py),
  [real transports/OpenAPI/negative scopes](../tests/unit/test_rest_transport_gate.py),
  [route-complete auth/roles](../tests/unit/test_rest_security_gate.py),
  [paged completeness](../tests/unit/test_rest_pagination_gate.py) and
  [examples/docs/disabled imports](../tests/unit/test_rest_examples_gate.py),
  decision [123](adr/decision-123.md).
  [Decision 149](adr/decision-149.md) retains exact foreground Unix socket
  ownership through default-SIGTERM replay on the main thread of a non-PID1
  process. Arm only after owned device/inode and mode bookkeeping; defer repeated
  TERM through original socket close, exact-inode unlink and pinned-parent close,
  then restore the original handler and signal termination. Custom/ignored
  handlers, PID1, non-main threads, TCP-only and activated manager-owned paths are
  unchanged. Unknown/replaced nodes and forced-death evidence stay preserved.
  Enforcement/evidence: [listener scope](../src/hfcache/server.py),
  [foreground signal tests](../tests/unit/test_server_signals.py),
  [foreground bootstrap tests](../tests/unit/test_server_bootstrap.py) and
  [activation lifetime tests](../tests/unit/test_server_activation.py).
- **`INV-014` — Admission receipts do not resume domain execution.** Persist
  before runnable/202, bind principal/key/request, fail stale policies closed,
  retain ambiguous history, and never infer success or replay from missing
  history. One bounded lane retains the cross-process archive flock.
  The receipt itself is the durable admission binding; only derived indexes
  rebuild. The accepted [original-intent contract](job-recovery.md) adds a
  separate permanent pre-admission/retirement fence, under the same store flock,
  without changing receipt states or granting replay. INV-023 governs its
  cross-process interlock, preservation and predecessor refusal.
  Key digests never expose raw keys. Bearer class namespaces and digest bytes
  survive rotation unchanged; Basic uses the versioned subject/key preimage from
  decision146, preserving handles across same-subject username/password rotation
  while separating other subjects and bearers. No new receipt field or printable
  surrogate key is introduced. All REST readers may observe operation metadata/results;
  key lookup searches only the caller's namespace. Unexpired terminal bindings
  retain the configured 30-day default window; count/byte limits refuse admission
  rather than evicting them. Interrupted/ambiguous/nonterminal/unsupported state
  never ages out. operation control state implements core/HTTP observation.
  bounded runner and private verifier adds the bounded FIFO lane, one absolute queue/lock deadline and a
  fresh fingerprint guard inside the service-owned archive lock. A runner never
  pre-locks or nests that service. Exact surviving verifier evidence is reconciled
  before interruption; unavailable/unsafe status preserves active receipts and
  closes execution across restarts. Metadata stays diagnosable. command routes submits
  its four keyed job routes with normalized typed bodies and 202 observation links;
  matching retries preserve the original binding. maintenance routes extends keyed admission
  to separate maintenance preview/apply, repair and guarded initialization URLs;
  previews grant no future apply authority. API-backed reader CLI's absent candidate field preserves
  historical installed-plan canonical key mappings; exact candidate text binds a
  new request and the receipt retains installed admitted fingerprint. independent REST client generates/exposes a retained
  key before POST and reports uncertainty without automatic replay; lookup and
  finite observation never cancel accepted work. CLI operation observation prints validated key
  before POST and operation ID after acceptance even quiet. One deadline covers
  event/status/result reads and retries; timeout/Ctrl-C retains handles and says
  accepted work may continue. Show/wait/lookup observe without submitting,
  cancellation or new-key replay. Detached admission never claims domain completion.
  Decisions [109](adr/decision-109.md),
  [114](adr/decision-114.md) and [115](adr/decision-115.md); [schema and compatibility](schemas.md#13-service-private-operation-control-state).
  Enforcement/evidence: [core store](../src/hfcache/api/operations.py),
  [HTTP observation](../src/hfcache/api/app.py),
  [core tests](../tests/unit/test_operations.py),
  [adversarial store tests](../tests/unit/test_operation_store_adversarial.py), and
  [HTTP history tests](../tests/unit/test_api_operations.py).
  Execution enforcement: [runner](../src/hfcache/api/runner.py),
  [context-scoped lock control](../src/hfcache/locking.py), and
  [runner/deadline/reconciliation tests](../tests/unit/test_runner.py).
  Trusted private running/domain-run progress updates the parent receipt; a stale
  private label without a live owned thread cannot establish executor liveness.
  independent REST client client enforcement: [strict settings/sources](../src/hfcache/client_config.py),
  [typed wire models](../src/hfcache/client_models.py) and
  [synchronous transport/observation](../src/hfcache/client.py);
  owned Unix streams make empty writes a no-op, preserving already-sent responses
  while retaining descriptor cleanup for actual nonempty I/O failures (decision119).
  [decision 118](adr/decision-118.md), [client contract](api-client.md).
  Evidence: [core client tests](../tests/unit/test_api_client.py),
  [config/source tests](../tests/unit/test_client_config.py),
  [real socket/TLS tests](../tests/unit/test_api_client_sockets.py),
  [adversarial wire/retry tests](../tests/unit/test_api_client_adversarial.py) and
  [actual locked base/server import smoke](../scripts/check-installations.py).
  Reader metadata does not change FS-12/INV-008's exact publication copy/verification
  authority; bulk transfer remains the independent consumer workflow.
  API-backed reader CLI enforcement/evidence: [reader CLI](../src/hfcache/cli.py),
  [finite aggregation/transport rendering](../src/hfcache/cli_client.py),
  [pure validation/authority](../src/hfcache/services/candidates.py),
  [candidate HTTP](../src/hfcache/api/commands.py),
  [authenticated CLI fixture](../tests/api_cli.py),
  [read CLI tests](../tests/unit/test_readonly_commands.py),
  [candidate tests](../tests/unit/test_api_candidates.py) and
  [reader/candidate adversarial tests](../tests/unit/test_api_candidates_adversarial.py);
  [decision 119](adr/decision-119.md). Server installation/host acceptance remains
  separate from these hermetic tests.
  CLI operation observation enforcement/evidence: [pure request types](../src/hfcache/services/requests.py),
  [bootstrap descriptions](../src/hfcache/services/bootstrap.py),
  [operational CLI](../src/hfcache/cli.py),
  [submission/observation helpers](../src/hfcache/cli_client.py),
  [typed deadline/event client](../src/hfcache/client.py),
  [write CLI integration](../tests/unit/test_cli_api_writes.py),
  [helper tests](../tests/unit/test_cli_operation_helpers.py) and
  [writer observation/adversarial tests](../tests/unit/test_cli_operations_adversarial.py);
  [decision 120](adr/decision-120.md). No client/service-stop proof replaces exact
  executor ownership or installed OS isolation acceptance.
  scheduled observation uses one application for named Unix/optional TCP activation and retains
  shared runtime lock inodes. Scheduled strict private schema-1 handles bind fixed
  sync/verify-full, endpoint/expected UUID/class and key/op, never bearer/digest/
  body/queue. Fsync key before sole POST; existing history permits lookup/observe
  only, repeated finite windows preserve oneshot lifetime, and exact terminal
  evidence alone permits removal. Unknown/malformed/future/mismatched state is
  preserved at exit 20. [Decision 121](adr/decision-121.md) and
  [schema§14](schemas.md#14-scheduled-client-observation-handle).
  Enforcement/evidence: [activation](../src/hfcache/server.py),
  [scheduled observer](../src/hfcache/scheduled_client.py),
  [release guard](../scripts/release-functions.sh),
  [activation fixtures](../tests/unit/test_server_activation.py),
  [observer recovery tests](../tests/unit/test_scheduled_client.py) and
  [release switch/drain fixtures](../tests/unit/test_release_installer.py).
- **`INV-015` — Verification isolation encloses persistence.** Non-estimate
  verification locks target resolution, hashing, report write and catalog merge
  in a credential-free no-IP executor. Estimates remain metadata reads.
  Lock/persistence enforcement: [command services](../src/hfcache/services/commands.py)
  and [multiprocess tests](../tests/unit/test_command_locking.py), guarded command services.
  The API runner/private verifier implement the strict peer-checked private protocol, dedicated startup
  and exact durable outcome/reconciliation primitives; Native units supply credential-free/no-IP policy while installed enforcement remains host acceptance. No unsafe
  ASGI-process fallback. Shared services never toggle the offline environment. Dedicated startup uses [startup-only offline initialization](../src/hfcache/offline.py)
  for the dedicated process, verified in [child-process tests](../tests/unit/test_offline_process.py).
  That helper alone does not deny IP sockets; decision [111](adr/decision-111.md).
  Protocol/process enforcement: [private client/framing/peer validation](../src/hfcache/verification_protocol.py),
  [worker runtime](../src/hfcache/verification_executor.py),
  [inherited-socket startup](../src/hfcache/verification_worker.py), and
  [executor/protocol tests](../tests/unit/test_verification_executor.py);
  decision [115](adr/decision-115.md). The command service's writer-only verification route
  has no HTTP-process execution path; [route tests](../tests/unit/test_api_commands.py)
  prove all three modes delegate and refuse unavailable private execution.
  These tests do not prove installed OS egress.
  [Decision 148](adr/decision-148.md) permits an explicit expected socket owner
  distinct from the exact expected kernel peer. It changes no worker UID, file
  mode, named-FD3 requirement, caller peer check, isolation or execution policy.
  Native packaging/evidence: [worker service](../packaging/systemd/hfcache-verification.service),
  [private socket](../packaging/systemd/hfcache-verification.socket),
  [activation/bootstrap tests](../tests/unit/test_verification_worker_bootstrap.py)
  and [unit contracts](../tests/unit/test_systemd_units.py); decision
  [121](adr/decision-121.md). See [deployment guide](deployment-centos-stream-10.md)
  for installed peer/confinement, NAS and other-host validation prerequisites.
  [Decision 128](adr/decision-128.md) adds a distinct PID1-only container-listener
  mode without a native bind fallback. Early inherited-FD/activation/credential
  audit precedes owned resources and shared imports; parent/instance ownership
  encloses listener creation, joined work and exact-inode cleanup. READY follows
  listener/store/worker initialization, never a sleep or conmon start. Only the
  worker's private directory becomes writable; API stays read-only. Offline/no-IP,
  no credentials, exact private protocol/results and no replay remain. Rootless
  API Requires+After worker.service; dormant .socket/native activation remain
  separate. Source fixtures and host probes do not prove actual container peer access.
  [Rootless deployment requirements](containers.md) require the actual peer path
  under Enforcing before/after drain/restart, with separate live NAS verification/
  workload checks. Rollback to 0.2.0 restores its worker-connection limitation.
- **`INV-016` — MCP has no mutation or job path.** Only explicitly registered
  metadata reads through a narrow read-service interface; no Hub, probes,
  persistence, recovery, or operation admission. The optional transport registers exactly fourteen approved metadata tools, no resources/prompts or REST OpenAPI conversion; only the distinct
  MCP-reader credential is accepted through a
  production supported verifier. Disabled mode imports/resolves neither package
  nor credential; one composed lifespan retains REST ownership and transport
  security. Stateless HTTP retains no legacy session/resumption store; session IDs
  grant no authority and every transport request authenticates. The narrow `/mcp`
  to `/mcp/` redirect is authenticated, relative and cannot reflect caller input;
  REST slash redirects remain disabled. One trusted public/native interface
  projection governs authentication, static writer/body policy and links, including
  configured-prefix collisions. Finite MCP replies are buffered/sanitized and
  bounded before headers; separate in-flight capacity adds no retained queue.
  curated metadata tools tool functions receive only a narrow async read protocol, no SDK app/
  request context, commands, Hub/credential resolver or writable helpers. Typed
  metadata results use explicit manifest/report projections. Inventory cursors
  bind complete selected rows/filter/policy while status headline/warnings remain
  fresh per page; immutable artifact cursors bind all sanitized headers/collections.
  Registered secrets never enter cursor hashing; changed bound content refuses. Exact SHA/
  publication reads never substitute current, and estimates/catalog reads never
  increase confidence or trigger persistence/rebuild. Registry/schema equality
  and success/failure archive/control-state snapshots prove the boundary;
  annotations alone do not. Mounted fixtures test registry/side effects and client behavior; installed
  acceptance remains separately scoped by the deployment status.
  Enforcement: [optional verifier/finite transport](../src/hfcache/mcp.py),
  [application boundary/lifecycle](../src/hfcache/api/app.py),
  [direct verifier/lifecycle tests](../tests/unit/test_mcp_mount.py) and
  [mounted streaming/security tests](../tests/unit/test_mcp_transport.py).
  Curated enforcement: [read-only projection backend](../src/hfcache/services/mcp_queries.py),
  [original tool functions/read port](../src/hfcache/mcp_tools.py),
  [five catalog tools/read port](../src/hfcache/mcp_catalog_tools.py) and
  [app-owned bounded facade](../src/hfcache/api/mcp_reads.py) and
  [catalog facade](../src/hfcache/api/catalog_mcp_reads.py).
  Evidence: [backend](../tests/unit/test_mcp_queries.py) and
  [mounted registry/tools](../tests/unit/test_mcp_tools.py).
  See [MCP](mcp.md), [decision 124](adr/decision-124.md) and
  [decision 125](adr/decision-125.md). The
  [mounted security checks threat/control/test map](mcp.md#read-only-boundary)
  distinguishes application snapshots and mixed-interface ownership from
  installed-host assumptions, with [malformed evidence/secret proof](../tests/unit/test_mcp_security_evidence.py),
  [closed authority/state snapshots](../tests/unit/test_mcp_security.py) and
  [mixed-interface/cancellation/drain tests](../tests/unit/test_mcp_concurrency.py).
  protected MCP client client/packaging guidance: [protected-file example](../examples/mcp-client.py),
  [setup/version/rotation/cost contract](mcp.md#connect)
  and [REST/auth/rotation/unit acceptance](../tests/unit/test_mcp_acceptance.py).
  The independent REST base client retains no MCP runtime requirement; example
  discovery grants no complete-artifact/copy or command authority.

FW-01/FW-03 above retain their historical baseline with the explicit
[108](adr/decision-108.md)/[109](adr/decision-109.md) amendment: scoped transport
dependencies and the bounded non-resuming lane are narrow explicit exceptions.
[Decision 112](adr/decision-112.md) records the actual HTTPX and `server` extra
addition and its material correctness rationale.
[Decision 124](adr/decision-124.md) adds standalone FastMCP only in the optional
`mcp` extra after committed REST acceptance, for maintained streaming protocol,
production token verification and composed ASGI lifecycle; base/REST installs
remain independent. No domain workflow framework is introduced.
[Decision 119](adr/decision-119.md) adds an explicit HTTPCore declaration at the
already-locked 1.0.9 version for resource-safe public Unix transport interfaces.
Enforcement: [Unix transport](../src/hfcache/unix_http.py) and
[descriptor/stream regressions](../tests/unit/test_unix_http.py).
No other workflow framework or runtime dependency is authorized.

## UBI 10 image-foundation qualification

[Decision 129](adr/decision-129.md) applies INV-003/005/010/015 to new service
foundations: all app/Caddy FROM stages use pinned minimal-viable UBI 10 micro.
Minimal contributes only Red Hat CA data; external uv/Caddy donors only verified
executables, not foreign OS/CA/defaults. Portable interpreter and locked app
versions stay fixed. Actual linkage, inherited/owned listener, notify/peer,
secret/seccomp/SELinux/UID/drain/lock proofs remain mandatory; a base label alone
establishes none. Superseded Debian success cannot stand in for UBI acceptance.
Enforcement: [app recipe](../packaging/containers/Containerfile),
[Caddy recipe](../packaging/containers/Containerfile.caddy),
[immutable pins](../packaging/containers/images.json),
[app builder](../scripts/build-container.py),
[Caddy builder](../scripts/build-caddy-container.py),
[public fetcher](../scripts/fetch-container-python.py) and
[foundation proof](../scripts/check-container-foundation.py).
Evidence: [app build tests](../tests/unit/test_container_runtime.py),
[Caddy build tests](../tests/unit/test_caddy_container_build.py),
[fetch tests](../tests/unit/test_fetch_container_python.py) and
[foundation tests](../tests/unit/test_container_foundation.py), with actual
image/worker/TLS fixture records and clean immutable artifact identities.

The optional UI uses the same API image and foundation. The foundation probe
records actual image size and rejects Node, frontend package managers, compilers
and browsers in addition to the existing installer/tool exclusions. The clean
[release constructor](../scripts/build-web-release.py) compares repeated UI,
wheel and sdist bytes; the [installer verifier](../scripts/web-release.py) binds
explicit source/UI/backend/helper indexes before staging. The original
asset/startup bounds and separate Python-only installation profiles stand.
Construction, installed role proof and production acceptance remain distinct.
For explicit full web native releases, [decision158](adr/decision-158.md) requires
a separate protected version/source interpreter copy without pip/ensurepip.
Never alter a shared managed donor or previous runtime to satisfy a new release.
The direct executable and original fixed aliases retain the existing native
helper proof; Python-only installation remains independent of frontend inputs.

## Tags and supplemental discovery metadata

- **`INV-018` — Separate curation, observations and archive authority.** Current
  validated config supplies operator tags, including disabled/empty entries;
  only an actual writer-observed snapshot supplies historical labels. Policy
  fingerprints exclude tags; curation has a separate versioned identity.
  Supplemental schema-1 records live only in optional `published/metadata/`.
  Each replacement and approved directory creation is independently atomic under
  the sole writer lock, initialized identity, storage preflight and TX-07 guards;
  this is a narrow FS-17/TX-01 exception without multi-file atomicity or replay.
  Unsupported/malformed/unsafe existing records remain preserved and refuse.
  Derived publication observations bind exact retained manifests and cannot
  establish membership or verification confidence. Reads never write, refresh,
  contact Hub or open payloads. Technical predicates bind one complete eligible
  variant in one publication; missing coverage stays unknown. Historical tags
  require backup. Inert metadata cannot resurrect pruned or purged content.
  The browser Library preserves current/historical tag provenance, configured/
  archived and current/retained scopes, and known matches versus whole scoped
  coverage versus loaded extent. Incomplete zero matches never prove absence.
  Separately read current inventory cannot lend size/integrity to another exact
  publication; logical byte counts cannot become physical disk usage or hardware
  suitability. Browser pagination may reuse only existing bounded decoded facets
  after a fresh main read matches normalized intent/page size, authenticated
  authority, archive/configuration context, catalog identity and whole scoped
  coverage. Explicit Refresh and changed/incompatible evidence obtain fresh facets;
  operational fingerprints alone cannot prove unchanged curation or publications.
  Server metadata-read requirements remain fresh. Filtering and paging confer no
  writer/Hub capability.
  Explicit tag editing uses the existing complete-entry managed configuration
  pipeline; it changes current curation, not a selected immutable publication.
  Unmanaged historical tags remain read-only until explicit reconfiguration.
  Configuration disable/removal never purges retained archive bytes.
  Repository details resolve current separately, then pin derived panels to the
  full selected SHA/publication and generation. Same-SHA repair is a new instance;
  unavailable exact identity never falls back. Missing supplemental evidence
  cannot erase independent authoritative manifest/inventory. Loaded history is
  not a complete repository audit, and copied consumer locators retain their
  declared base without becoming HTTP payload-serving paths.
  A process-local parser memo may reuse only frozen references/manifests keyed
  by exact freshly read bytes and structural ceilings. Every lookup follows
  the original no-follow open/read and entry/byte charge; all authority joins
  remain fresh. At most512 reference inputs of at most4KiB and one64KiB–8MiB
  manifest input are retained, bounding raw keys at10MiB separately from decoded
  and concurrent-worker memory. Other models/sizes parse normally; failures,
  membership, negative lookups and query results are never memoized. See
  [decision157](adr/decision-157.md).
  **Independent card capture:** [decision 142](adr/decision-142.md)
  adds independent schema-1 `RepositoryCard` records in `published/metadata/cards/`
  under the same lock/atomic/preservation guards. Only writer capture may read
  exact manifest-listed root README and perform its bounded source-copy digest
  check; it never changes publication verification confidence. Card reads open
  adjunct/authoritative metadata only, preserve exact retained identity and do
  not fall back. Writer capture and exact metadata-only reads are implemented; the renderer remains separate. Missing capture is explicit,
  vanished retained identity is404, and corrupt/unsafe records refuse. GET shares
  the bounded metadata lease through encoding/send/disconnect, creates no files
  and takes no archive writer lock. Existing observations, public refresh
  fields/counts and their schemas remain unchanged. Non-present cards retain no
  body; incomplete capture warns without undoing publication success. See
  [card contract](discovery.md#repository-card-design).

Contract: [discovery](discovery.md), [record schemas](schemas.md#17-supplemental-discovery-records),
[decision 133](adr/decision-133.md). Record enforcement: [strict models](../src/hfcache/catalog_models.py),
[bounded no-follow storage](../src/hfcache/catalog_storage.py),
[active caller lock](../src/hfcache/locking.py) and
[crash/identity/preservation fixtures](../tests/unit/test_catalog_storage.py).
Extraction enforcement: [bounded static access](../src/hfcache/catalog_extractors.py),
[inert parsers](../src/hfcache/catalog_parsing.py) and
[hostile declaration fixtures](../tests/unit/test_catalog_extractors.py).
Variant enforcement: [GGUF bounded headers/grouping](../src/hfcache/catalog_gguf.py)
and [synthetic mapping/shard/budget fixtures](../tests/unit/test_catalog_gguf.py).
Scoped declarations: [weight indexes/headers](../src/hfcache/catalog_weights.py)
and [scope/pointer/ambiguity fixtures](../tests/unit/test_catalog_weights.py).
Lifecycle enforcement: [joined writer capture](../src/hfcache/catalog_capture.py),
[sync/repair service](../src/hfcache/services/commands.py) and
[retained/repair/failure fixtures](../tests/unit/test_catalog_lifecycle.py).
Refresh enforcement: [typed offline service](../src/hfcache/catalog_refresh.py),
[bounded ref inventory](../src/hfcache/catalog_inventory.py),
[scope/failure fixtures](../tests/unit/test_catalog_refresh.py) and
[keyed replay fixture](../tests/unit/test_catalog_refresh_replay.py).
Query/transport and browser composition require their applicable independent
validation. Offline evidence is not production acceptance.

Query enforcement: [shared catalog reader](../src/hfcache/services/catalog_queries.py),
[strict query/payload models](../src/hfcache/catalog_query_models.py) and
[scope/variant/privacy fixtures](../tests/unit/test_catalog_queries.py), with
[authority and containment regressions](../tests/unit/test_catalog_read_boundaries.py)
and [fresh-byte parser regressions](../tests/unit/test_catalog_authority_cache.py).
Present and missing observations both require fresh authoritative publication
binding; eliminating duplicate work never makes an adjunct authoritative.
Sanitize before predicates, counts and cursor identity; opaque source curation
fingerprints are withheld from read projections. Whole selected coverage and
finite aggregate bounds apply before paging.
REST enforcement: [catalog adapters](../src/hfcache/api/catalog.py), the existing
[metadata pool/render boundary](../src/hfcache/api/app.py) and
[HTTP grammar/auth/cursor fixtures](../tests/unit/test_api_catalog.py) preserve
strict existing wrappers and whole-archive read capability.
Refresh admission: [strict intent DTO](../src/hfcache/api/command_models.py),
[keyed writer adapter](../src/hfcache/api/catalog_refresh.py) and
[HTTP replay/wait/disconnect/restart fixtures](../tests/unit/test_api_catalog_refresh.py)
reuse the same lane/guard/result ownership without widening verifier authority.
Client enforcement: [typed HTTP methods](../src/hfcache/client.py),
[pure catalog validation/collection](../src/hfcache/client_catalog.py),
[pure refresh DTOs](../src/hfcache/catalog_refresh_models.py) and
[inert human rendering](../src/hfcache/catalog_display.py), with
[client consistency/import fixtures](../tests/unit/test_catalog_client.py) and
[actual HTTP CLI evidence](../tests/unit/test_cli_catalog.py), preserve the base
reader boundary and exact server Envelope identity through complete collection.

Catalog normalization under INV-018 must not bypass INV-002: suppress casefolded
registered-secret representations before matching, facets and cursor identity.
Enforcement: [catalog checks](../src/hfcache/services/catalog_queries.py),
[explicit folded literal check](../src/hfcache/redaction.py) and
[adversarial evidence](../tests/unit/test_catalog_adversarial.py).

INV-018 lifecycle/compatibility enforcement also includes
[real repair/prune/purge discovery](../tests/unit/test_catalog_final_lifecycle.py)
and [actual isolated installed targets](../tests/system/test_catalog_compatibility.py).
Old goldens remain identical; unknown adjuncts never restore membership or
confidence. Target-specific config/layout/client refusals require preservation
and guarded validation, not deletion or a universal compatibility assumption.

<a id="replacement-browser-ui-design"></a>

## Browser UI

Optional Basic and authenticated SPA/static serving preserve existing REST
bearer and fourteen read-only MCP behavior.
Protected host status and fresh Basic job proof are implemented under
[decision150](adr/decision-150.md); configuration and fixed host writes retain
their separate guarded contracts.
The API pins helper-address directories with no-follow `O_PATH` handles, requiring
search access without directory reads or listings; binding-leaf and peer guards
remain mandatory.
See the [browser guide](web-ui/README.md) and decisions
[140](adr/decision-140.md)–[143](adr/decision-143.md) for the corresponding
application, authentication, content and artifact boundaries.

Deployment must satisfy the selected profile's
[validation requirements](web-ui/deployment.md).
[Compatibility](web-ui/migration-and-rollback.md) governs old-reader refusals,
rollback prerequisites and preservation of unknown original outcomes.

- **`INV-019` — Authenticate browser presentation inside the application.** The
  existing Caddy/TLS/Unix upstream serves one API-owned SPA; no global edge Basic
  gate, second frontend server/listener, public static exception or deployed Node
  runtime. One protected bounded Basic provider produces internal stable subject
  and capabilities, never MCP authority or implicit host privileges. Preserve
  strict legacy capability/receipt credential-class schemas and bearer key
  identity. Unsafe Basic requires configured exact Origin, JSON and non-simple
  application header; cheap limits precede bounded password verification.
  Browser JSON POSTs preserve Origin with same-origin request referrer policy;
  null Origin remains refused. GETs, response policy and external links retain
  no-referrer, with same-origin mode and refused redirects on API requests.
  Immutable indexed non-archive assets, strict route-specific fallback, controlled
  prefixes, no-store data and restrictive CSP preserve the management boundary.
  Bootstrap and UI permission context have independent schemas. Basic source
  verification/admission/CSRF/key ownership are implemented under decision146;
  mounted real-browser challenge, shared-Caddy serving and installed profile
  evidence remain separately required.
  [Decision147](adr/decision-147.md) fixes Basic-only UI assets/aliases/errors,
  protected captured bytes and mount-alias proof without archive target I/O,
  actual installed wire/build bootstrap identity, exact UI-only history routes,
  deduplicated headers/private hashed cache and bounded stream/disconnect lifetime.
  Disabled UI performs no asset/mount read. No new runtime/frontend server or
  Node dependency follows; source/installed conformance remains explicit.
- **`INV-020` — Host administration has a separate narrow privileged boundary.**
  Mandatory SELinux Enforcing and exact `hfcache_host_helper_t` confinement apply
  from first exec to all helper children. Distinct archive/Hub/credential/secret
  object types deny payload reads through direct paths and aliases. Actual
  enforcing proof in all helper phases is required; masks and fixed trusted
  code alone are insufficient. No permissive fallback,
  domain escape, policy administration or relabel permission follows. Bind the
  selected CIL and independent root installation receipt; root policy/label
  changes require fresh receipt/index and restart. Preserve existing capability,
  namespace and credential restrictions; this adds no category grant.
  Whole-host executor UID classification uses only read-only process-domain
  file state and search/getattr on process directories, with no-follow `O_PATH`
  ancestors. These type-wide permissions include other proc files subject to
  DAC/read gates; attachment denial alone is not universal environment secrecy.
  Distinct payload object denials and every existing neverallow remain mandatory.
  Fixed unit-link validation permits only `systemd_unit_file_t:lnk_file`
  `getattr`/`read`, with root ownership, stable metadata and exact indexed target
  checks. This type-wide metadata/follow grant adds no link mutation or target-file permission.
  Fixed rootless vendor-broker validation permits `dbusd_unit_file_t:service`
  `status` and file `getattr/open/read` only. These type-wide metadata rights
  retain the closed vendor selector, protected fragment/drop-in and live-process
  proof; they grant no unit control, mutation or payload authority. User-manager
  journal denials remain evidence even when its audit channel is unavailable.
  Only the trusted system manager gains directory `mounton` on the custom
  secret, Hub-state, archive and runtime types to install the existing fixed
  inaccessible masks and writable runtime bind before helper exec. The helper
  gains no mount or additional object right; retain labels, masks and existing
  runtime permissions and prove actual enforcing startup.
  Root independently provisions the fixed root:root0755 runtime parent and its
  root:service-group0750 API child before helper start after each boot; manager
  mount permission does not imply creation.
  Existing unsafe runtime objects remain preserved and refuse startup.
  Fixed existing rootless network-state directory recognition permits only
  `ifconfig_var_run_t` directory `getattr`; no new search/enumeration, mutation,
  file access, network authority or namespace entry follows.
  Only the application config leaf shares a read-only type with containers;
  private helper authority stays private. Mutable Hub home and the entire cache
  root use a separate helper-denied state type. Validated rootless helper opt-in
  removes relabeling from only those two API binds, preserving default/other-role
  argv, with the separate fixed archive-lock exception below. Prove persistent
  contexts and original/new leaf labels across application
  operations and restart; neither directory labels nor source tests suffice.
  [Decision159](adr/decision-159.md) requires the enabled rootless API and worker
  to preserve the independently provisioned original archive lock's dedicated
  `hfcache_host_helper_archive_lock_t` label. Both launchers and the rootless
  mixed-ID observer bracket no-follow metadata/context checks; require original
  service ownership,0600/single-link ordinary file, `object_r` and `s0`.
  Helper file rights are `getattr` only, with payload/map/write/lock neverallows;
  exact `container_t` retains only existing lock-use rights. No generic payload
  grant, automatic creation/repair/relabel, new receipt role, worker authority
  projection or native label prerequisite follows. Recreated locks require
  independent root provisioning and fresh bound policy receipts.
  [Decision162](adr/decision-162.md) additionally binds one of exactly two
  rootless account homes in the protected deployment index: `/var/lib/hfcache`
  (also the legacy omission default), or `/var/lib/hfcache/container-home`.
  Measured passwd UID/GID/home must match the indexed principal/home and original
  runtime/engine authority throughout observation. Derive fixed HOME, override
  and lock paths from that choice; no arbitrary path, fallback store search,
  account/store migration or cleanup follows. Mask both fixed secret roots and
  retain exact lock/SHM labels, original namespaces/capabilities and fifteen-role
  receipt. Native keeps its original home; older helpers refuse extended indexes.
  Image payload/JSON files and image directories remain helper-mutation-denied.
  Only the two independently provisioned existing rootless64B image/layer locks
  and the fixed stock runtime alive/mountpoints locks of0B/64B use the separate
  engine-lock type with bounded coordination rights. The mountpoints path is only
  `/run/user/<protected host UID>/containers/overlay-layers/mountpoints.lock`;
  it introduces no generic temporary-file writes or new label role. Reboot/recreation requires fresh root
  provisioning. The fixed alive path does not authenticate database overrides;
  default runtime/configuration/database-epoch proof and engine-account trust
  remain prerequisites, with nondefault state unsupported. Fresh
  fixed-path no-follow metadata/label checks bracket the engine read; absence,
  wrong/default-recreated labels or changes during inspection refuse. The
  type-only receipt supplies no historical inode pin for prior same-type swaps. No image-type
  write grant, lock creation/cleanup authority or native engine prerequisite
  follows. Lock-record updates are allowed effects, not a no-writes claim.
  Shared engine mutex coordination has a distinct twelfth type-only role and
  label for only the existing fixed stock2048-lock0600/82488B segment. Mapping
  stays denied for ordinary lock files. Exact root:root01777 sticky `/dev/shm`
  is the sole writable ancestor exception. Full intra-capture metadata joins
  remain strict; across the command allow coordination timestamp changes while
  binding stable inode/label/principal/size/mode/link/ancestor identity. No content
  integrity, historical inode pin, automatic recreation/labeling or native engine
  prerequisite follows. Fresh root provisioning after reboot/recreation is required.
  The API remains unprivileged with no broad writable host/control-socket access.
  Fixed peer-verified helper grammar plus explicit internal capability and
  protected host policy authorize only guarded config and existing fixed schedule/
  observer/diagnostic functions. Bind actual release/profile/peer and exact
  revisions/invocations at execution. Preserve original config lock, full base/
  candidate bytes, required preview, predecessor and exact confirmation, releasing
  config lock during Hub work. No generic paths/commands/units, verification-timer
  changes, target stops, new scheduler or automatic replay/rollback/cleanup.
  Durable private outcome evidence and original handles survive interruptions.
  Unproved rootless schedule/observer bindings deny; supported native positive
  behavior requires real isolated proof. [Decision150](adr/decision-150.md) fixes
  protected root-owned index/policy/key/address, original SO_PEERPIDFD and every
  fragment's kernel credentials, API-only rootless RO parent attestation, eight
  unqueued exchanges and aggregate bounded inspection.
  Each directory/authority table retains a1024-entry limit; cumulative charged
  file/metadata work, including child work and rechecks, is limited to4096
  operations and64MiB within15 seconds. The rootless API init's
  cgroup ends in its complete inspected CID's libpod scope or that scope's one
  fixed `container` child; retain the exact path and refuse arbitrary descendants
  or CID-prefix matches. Cgroup membership never replaces the other peer proofs.
  Fixed rootless manager reads use the indexed account's session bus,
  with a closed environment forcing that transport instead of the private
  user-manager socket. Bus responses never replace the independent
  manager/process/container and original socket-pidfd checks. The stock
  `unconfined_dbusd_t` session-broker variant receives only type-wide
  `unix_stream_socket connectto` and `dbus send_msg` from the helper domain,
  plus process-getattr for its fixed inert-role context and link-read for the
  exact kernel exe read/follow. These type-wide metadata rights add no link
  getattr, file-body, ptrace, signal, transition, ioctl or manager-control right.
  The message permission covers the broker's driver/fallback authorization;
  it is not restricted by SELinux to a path, UID, unit, method or read-only
  operation. The protected indexed UID/bus address, closed metadata argv,
  strict parser and independent peer/manager/process/container checks retain
  the application boundary. This compatibility rule changes no helper
  application operation or closed dispatch grammar. No reverse message,
  service-acquisition, file, ioctl, capability, transition or archive/secret
  permission is added; require fresh installed proof.
  Both admission and queue
  dispatch require fresh Basic proof outside metadata/store/domain locks; original
  observations and bearer/MCP rules remain unchanged. Managed startup preserves
  only bounded ambient SETUID, then clears all ambient/inheritable bits before
  threads or children; steady root effective/permitted/bounding sets contain
  only SETUID/SETGID. A separate fixed engine child may enter only the verified
  service account's USER namespace, never MNT/PID/NET. At fixed read-only
  API/verification inspection or complete running-inventory exec, only
  DAC_READ_SEARCH and SYS_ADMIN remain in that USER
  namespace's effective/permitted/bounding sets (bits2+21, mask0x200004);
  inheritable/ambient are empty with locked securebits0xCE.
  [Decision151](adr/decision-151.md) supersedes only the former SYS_ADMIN-only
  engine rule. Read/search DAC bypass covers reachable inodes whose UID and GID
  both map, not just fixed metadata paths; it grants no write or regular-file
  execute bypass and does not replace MAC checks. No initial-USER DAC capability
  is granted. SELinux never authorizes DAC_OVERRIDE; its bit must be absent at
  verified steady/fixed-exec boundaries. Prove the unchanged masked MNT belongs to initial USER and
  actual MNT/zero-flag entry, MNT unshare, archive/Hub/IP access are refused.
  The original observer keeps its initial USER and masked MNT namespaces.
  Its fixed cross-USER keeper read may require SELinux `cap_userns sys_ptrace`
  mediation of the kernel's namespace-owner authority; no initial-USER SYS_PTRACE
  capability bit is added. That class permission is not a READ/path selector.
  Mandatory helper-to-domain `process ptrace` neverallow preserves new
  attachment-class denial, not universal memory secrecy: read-gated proc
  environment access is a separate case. Fixed credential-file delivery and
  actual API/worker/Caddy/helper environment-hygiene proof must exclude secret
  values. Actual owned attachment-class memory-read and archive-inode/FD denial
  remain required, separately from source proof. These
  are controlled execution observations, not lifetime capability guarantees
  across arbitrary further USER transitions. No host capability outside that
  ceiling, generic selector or new module authority follows. Source and isolated
  installed conformance must be recorded separately; future write grammar
  remains denied until implemented
  and accepted.
- **`INV-021` — Browser domain evidence is precisely decoded before use.**
  Mechanically derive route/mode payload types and reconstructing decoders from
  audited Python authorities. Require serialized fields, reject unknown versions
  and forbidden keys, preserve omitted/null/false/zero distinctions and fail
  generation on unsupported schema or unaudited semantic changes. Bound UTF-8,
  nesting and work. Reject invalid Unicode and duplicate keys across literal
  and escaped spellings. Charge the byte budget before use. Validate
  original numeric source and safe integer bounds before conversion or display.
  Domain failure, validated partial evidence, API problem, malformed protocol,
  transport failure and unavailable observation remain distinct; none creates
  fabricated empty/healthy data or action readiness. Named same-origin requests
  retain configured prefixes, validated links, auth/archive/publication scope and
  original operation identity. No redirects or automatic mutation retries.
  Document departure retires owned and queued reads before follow-up requests;
  a dirty-form Stay preserves usable owners. History restoration revalidates
  only its current route and never replays admitted work. Aborted started reads
  retain rejection ownership without extending their deadline.
  [Decision 145](adr/decision-145.md) defines this independent browser boundary;
  it changes no server wire format, archive authority or CLI/MCP authentication.
  Independent UI schemas and context binding under decision147 use generated
  structural semantics plus platform crypto before trusted bootstrap/mount.
  Configured identity never substitutes for archive health. JSON operation links
  retain raw identity; URI headers/navigation encode trusted complete paths.
  Malformed acknowledgments still retain the original key without replay.
  For legacy admission, a route-independent browser controller persists the original key before POST
  under a closed32-record/64KiB recovery bound; storage failure or unresolved
  work blocks conflicting submission without evicting handles. Restored records
  are unverified. Only a proven fresh pre-fetch refusal may durably remove its
  own prepared record before unblocking; no restored not-submitted flag or
  missing-receipt cleanup exists. Basic-subject and legacy bearer namespaces
  remain separate; ID import proves no creator/key association. Compatible
  explicit reconnect retains original admitted scope while fresh authority/auth
  generation invalidates private evidence. Stop observing aborts local reads,
  never execution. A hidden document pauses original-operation polling and
  owned retries, aborts its observation GETs and fences late callbacks. It also
  gates explicit original configuration/host-outcome reads; hiding cannot donate
  fresh protected-outcome proof after return. Original keys and accepted POSTs
  survive independently. The accepted [original-intent amendment](job-recovery.md)
  permits bounded GET-only reconciliation on visible authenticated restore,
  reconnect and return. Hidden or superseded responses cannot supply fresh proof;
  a late admission acknowledgement only preserves handles. Explicit retirement,
  job POST and protected-effect confirmation remain deliberate actions.
  Shared32MiB encoded retention, route-clamped8MiB responses,
  finite concurrency/retry/time/cycle/event bounds and advisory cross-tab notices
  never manufacture outcomes or execution authority. API interruption cannot
  clear separate unknown protected configuration effects.
  Selected database resource/job flows use explicit configured authority and
  current grants independently of legacy storage/readiness. They share the same
  bounded RAM/read budgets and authentication/visibility fences. Fresh sessions
  discover server jobs; lost acknowledgements retain the original RAM key for
  GET-only reconciliation. Save preserves raw edits on conflict/uncertainty;
  Save and sync admits only the saved version, without a browser-storage prerequisite.
  A reviewed legacy managed-configuration draft binds its exact base, managed edits and original
  successful complete preview. Local intent review and synchronous validation
  cannot substitute for that assessment or installed confirmation. Explicit
  original-key-bound host outcome reads remain separate from generic receipt
  polling; stale/conflicting drafts require deliberate compare/reload/re-edit,
  never silent tag merging, automatic retransmission or stored draft restoration.
  A fresh original-key lookup plus exact application/archive-bound protected
  outcome may release only the current-session submission precaution when a
  verified terminal API receipt and `pending=false` confirmed/unchanged result
  establish known configuration effects. This RAM-only proof changes no saved
  record/receipt and is cleared on reconnect; unchanged is not installation.
  Administration keeps API readiness, archive reachability/capacity, verification,
  metadata coverage and software identities separate. A false degraded flag with
  no observed full verification is not a healthy-history claim. Warning guidance
  and journal navigation never submit work; failed or stale observations cannot
  supply zero counts, current health or local action readiness.
  Browser maintenance requires complete successful preview evidence and one-use
  local confirmation, while server scope and archive proof remain fresh under
  the original lock. Blocked recovery and empty eligible scope cannot arm Apply.
  Finding-based repair rechecks exact retained evidence without inventing a
  publication compare-and-swap request; reviewed and actually retired/replacement
  identities remain distinct. Unknown effects preserve original handles without
  automatic replay. See [decision 117](adr/decision-117.md).
  Library filter fragments remain bounded under fixed shell routes and encode
  only supported API predicates, never request-selected authority. Main/facet
  pages and enrichment remain finite; stale or contradictory pages cannot become
  successful empty data. Joins use validated authority/type/ID and exact
  publication pairs rather than row positions or a presumed global snapshot.
  Compatible pagination reuses only charged facet slots after fresh main proof;
  facet continuations and independent failures remain scoped. Initial/filter/
  page-size/explicit Refresh reads obtain fresh facets, while enrichment remains
  fresh. No second unbounded cache or read/retention/concurrency bound increase
  follows. Authentication, route departure and newer generations fence late work.
  Recognized type-aware detail routes accept only bounded paired publication/tab
  fragments. Selection changes invalidate late old responses. Legacy whole-manifest
  reads retain existing byte/integer bounds despite locally paged file tables.
  Indexed details use bounded exact header/file/dependency projections with
  [explicit observation scope](#indexed-metadata-observations).
  Large file tables virtualize their accepted metadata with at most24 file rows
  mounted, plus inert spacers. Keyboard navigation and explicit file-number
  jumps reach every loaded row; focused rows remain mounted across scrolling.
  One selected file's full metadata remains available outside the viewport.
  Exact publication changes reset the window and selection before presentation;
  virtualization neither truncates the manifest nor fetches payload files.
  Manifest-file digests are never invented from reserialized HTTP JSON.
  Leaving repository details releases its query subscriptions and aggregate
  payload references, including ready evidence. Retained navigation identity
  grants no read ownership: returning creates fresh scoped handles and rechecks
  selected membership without latest fallback. Other features acquire their own
  reads under the unchanged duplicate guard and shared bounds; accepted operation
  ownership remains independent. See [decision 145](adr/decision-145.md).
  Verified README presentation retains exact source/digest identity in the
  Sanitized source view. Closed lazy React Markdown/GFM formatting adds finite
  pre-parse and AST bounds, disables active content and automatic assets, and
  resolves safe links only against pinned upstream identity. Source-derived IDs
  cannot clobber application navigation; formatting refusal stays local. Capture
  omission is not repeated against legitimate sanitized leading rules. See
  [decision155](adr/decision-155.md); card API availability alone proves no DOM
  or installed-browser conformance.

Detailed required behavior and fixed bounds: [server](server.md#web-ui-design-and-current-availability),
[API](api.md#web-ui-and-administration-design),
[security](security.md#browser-administration-design),
[record families](schemas.md#18-web-ui-and-administration-records).
Enforcement is established by the corresponding implementation and tests;
installed confinement requires the selected profile's validation.


## Original intent closure

- **`INV-023` — Retired original keys cannot regain execution authority.**
  Separately versioned permanent dispositions bind archive and existing
  authenticated key namespace under the admission store flock. A durable
  admitted receipt cannot be redefined by a later denial. Fresh validated
  pre-admission refusals may close keys; missing history or ordinary errors
  remain unknown. Explicit Basic-own-key historical retirement requires fresh
  whole-worker/helper protected-effect proof, exclusive cross-process
  admission/executor interlock, original archive flock and final store rescan.
  Independent shared open-file-description leases overlap queue/worker handoffs;
  helper exchanges never run under store/runner/domain/config locks.
  Coordination proof uses a fixed bounded metadata child for service-owned
  runtime traversal; the threaded helper retains its credentials. No lock body
  is opened or locked by that child and no active guard is assumed. Closed
  replies bind the same deployment, complete lock metadata/contexts and parent
  identity across review; the daemon checks the actual API PID's exclusive
  companion flock in `/proc/locks`. Missing or changed objects refuse without
  provisioning or permission repair. Whole-host review requires exact
  real/effective/saved/filesystem UIDs with coherent PID birth and UID observations
  through classification; ownership, kernel labels, or failed reads never
  authorize skipping a process. Rootless notify-worker review joins the indexed
  unit MainPID to inspected ConmonPid and a separate unique exact foreground
  Podman command, full CID/image/payload and coherent births; exec API/Caddy
  MainPID semantics remain unchanged. Missing, duplicate or changing joins
  refuse under the existing bounded read-only engine transport. Fixed inert
  cohort executable proof retains/rejoins protected no-follow O_PATH metadata,
  never unused executable bodies; the kernel exe inode joins that retained leaf
  before/after classification. Only init/dbus executable file-getattr grants
  are added. Exact role/process joins and budgets remain. Unknown paths,
  substitutions and failed observations refuse. The non-dumpable stock PAM child
  instead
  requires a separate exact protected-manager/parent/init.scope/command/init_t
  and credential/proc lineage proof, revalidated without following its exe link
  or claiming image identity; no readlink-error or unknown-process fallback.
  The already engine-authenticated pause keeper accepts only PID1 adoption or
  its authenticated manager as parent, with captured owner/maps joined to the
  prepared namespace proof and unchanged exact executable/argv/domain checks.
  Archive review validates at most1024 whole journals plus the sentinel, charging
  enumeration and reads separately within2049 work operations and unchanged
  1MiB artifact/8MiB aggregate ceilings; exhausted or unfinished evidence refuses.
  Prior uninterlocked executors require actual reviewed deployment drain. Retirement
  preserves historical uncertainty and handles; no job replay, cleanup or
  protected-effect confirmation follows. Original refusal fields never change;
  its null review may gain one complete historical-retirement proof. A later
  refusal cannot prove an earlier missing transmission never executed.
  Fences never expire; quotas refuse
  rather than discard them. Normal effect readiness requires explicitly
  provisioned state and never recreates missing fences. Safely pinned degraded
  stores may serve compatible exact-ID observations with admission/review closed;
  unsafe parent/store-lock opening refuses startup. Rollback retains a compatible
  enforcing reader/admission binary; the exact predecessor must refuse new
  admission on the retained new state. Browser schema-1 migration preserves
  all original evidence and remains unverified until fresh bounded GETs.
  Browser causal refusal proof requires its new submission's typed closed reply
  and authenticated own-key GET; restored proof requires the same saved
  disposition ID. Older unknowns cannot borrow a later refusal. Visible recovery
  uses existing bounded read pools; hidden, superseded or cross-tab callbacks
  cannot donate freshness. Generic disposition proof never clears independent
  configuration/host-effect precautions. Reviewed retirement preserves original
  IDs, receipt identities and summaries as historical evidence; retained-ID
  review readiness is fresh RAM-only own-key unknown proof. Contradictory
  not-admitted/admitted bindings remain operator-only conflicts. Closure fences
  older record-specific observation tokens.
  Server enforcement: [dispositions/store](../src/hfcache/api/operations.py),
  [independent leases](../src/hfcache/api/intents.py),
  [review routes](../src/hfcache/api/intent_routes.py),
  [focused durability/reader tests](../tests/unit/test_intent_dispositions.py)
  and [review/handoff tests](../tests/unit/test_intent_review.py). Browser and
  actual installed conformance remain separate.
  See [decision 164](adr/decision-164.md), [protocol](job-recovery.md) and
  [schemas](schemas.md#133-original-intent-dispositions-schema-1).

## Fixed host effects

- **`INV-022` — Host effects retain exact original intent independently of archive work.**
  Only the fixed sync timer and proven original scheduled-observer process may
  be controlled through independently protected native grants. A separate bounded
  lane owns only those two routes; startup and drain cannot claim another lane's
  receipts or resume requests. The original archive lane/flock remains single.
  Exact schedule revision, original boot/invocation/pidfd/start proof and durable
  HMAC-authenticated intent precede effects. Missing outcomes stay unknown;
  original-key reads never replay or clean up. Stored file, manager ACK, original
  process exit and backend completion are distinct facts. Rootless unproved
  controls remain denied. Native activation requires protected legacy schedule/
  observer permissions disabled or safely absent, with fresh drift checks and
  operator drainage of older admitted privileged calls. Observer control also
  requires its optional exact indexed system-unit context fragment, dedicated
  confined domain and scheduled-state label, with fresh manager/original-process
  SID joins before admission and signaling. Missing observer provisioning denies
  only that control; it cannot disable a separately proved schedule grant or
  misreport a running original observer as inactive. No init_t signal grant,
  unconfined fallback or automatic context/label installation is permitted.
  Only after retained original-pidfd exit proof may native observer-stop final
  validation accept disappearance of its one previously captured fixed systemd
  credential mount, with full original raw identity. An unchanged projected table
  cannot hide a replacement. The target must be one mount rooted at `/`, with
  filesystem/source `tmpfs` and `ro,nosuid,nodev,noexec`; malformed, duplicate,
  writable or non-tmpfs targets grant no exception. Optional `noswap`/`nosymfollow`
  flags are not required. All other ordered captured mount observations and
  protected authority stay identical; missing/ambiguous proof, additions,
  changed/replaced/duplicate mounts or unrelated removals refuse. Original capture
  remains strict. No generic baseline refresh, path-prefix exclusion, payload
  read, mount/unmount, cleanup or new permission follows, and no pending handle or
  unknown Stop is reconciled by that observation.
  Journal sources, cursor,
  time, bytes and concurrency
  are finite; logs never establish job completion. Preserve HostStatus schema1
  in rendered controls as well: use the dedicated fresh observer authority for
  host actions, retain explicit independent denials, consume local review once
  and retire it on every raw edit. Systemd normalization/next-elapse text describes
  server interpretation, never an invented API timezone or browser-local time.
  Verification timer display cannot offer timer changes. Preserve original-key
  recovery on Administration without implicit resubmission. Existing
  bearer/MCP/receipt schemas remain unchanged. See [decision156](adr/decision-156.md)
  and [host administration](host-administration.md).

## Indexed metadata observations

- **`INV-024` — Indexed reads declare observation truth.** A controller-owned
  local SQLite projection is rebuildable and subordinate to archive evidence.
  One write lane, validated coherent generation promotion and bounded read
  transactions separate ingestion from requests. Reused unit statements cannot
  inherit owner transaction or checkpoint permissions. Lost owner-control isolation
  closes the writer and prevents later unit execution. Requests perform no
  archive/Hub I/O, never trigger refresh and never fall back to live reads. Missing usable
  generations refuse; incomplete scans cannot authorize deletion or empty success.
  The collector revalidates inventory and transaction state before replacement.
  It holds neither the SQL writer nor the archive mutation lock while reading.
  An overdue source worker keeps its slot and its late result cannot promote.
  Terminal command hints are volatile and cannot affect command results.
  Collector health and estimate observations are independent of catalog selection.
  Freshness, domain times, scope, coverage and imported policy accompany indexed
  results. SQL consistency never certifies current physical existence. Query
  predicates, facets and cursor identities enforce current redaction. Existing
  configuration/job authority, mutation exclusion and consumer verification remain.
  Bounded result memoization binds the same immutable generation and authenticated
  visibility cohort, including exact manifest header/file/dependency pages. Each
  hit reads current SQL health and rechecks output budgets and current visibility.
  Each observation comes from the current SQL snapshot. Health observations and
  failed results stay outside it. Indexed REST seals a size-checked body and
  rechecks the raw credential registry before delivery. Existing legacy streaming
  and final MCP transport guards remain in force.
  A qualified read selects each target's generation in one SQL snapshot.
  An incomplete or failed scan preserves the last selected generation on that
  target and records its own freshness. A target awaiting its first usable
  generation contributes unknown coverage. One collector slot serves the
  targets and retains an overdue source until it joins.

Contract: [indexed discovery](discovery.md#indexed-observations),
[decision 167](adr/decision-167.md), [writer control isolation](adr/decision-170.md).
Contract enforcement:
[observation models](../src/hfcache/read_models.py),
[local SQLite ownership](../src/hfcache/read_database.py),
[writer authorization tests](../tests/unit/test_writer_authorization.py),
[checkpoint-role tests](../tests/unit/test_checkpoint_role.py),
[bounded read-lease tests](../tests/unit/test_read_database_pool.py),
[reader lifecycle tests](../tests/unit/test_reader_lifecycle.py),
[target and evidence constraints](../src/hfcache/read_projection_schema.py),
[validated evidence normalization](../src/hfcache/read_projection.py),
[indexed query capability](../src/hfcache/services/indexed_queries.py),
[bounded catalog retention](../src/hfcache/services/indexed_cache.py),
[request-time visibility predicates](../src/hfcache/read_visibility.py),
[session-owned indexed query evidence](../web/src/state/indexed-observation.ts),
[composed Library state](../web/src/library/indexed-library-state.ts),
[exact indexed repository pages](../web/src/repository/indexed-repository-state.ts),
[explicit versioned REST routes](../src/hfcache/api/indexed_reads.py),
[fourteen indexed MCP adapters](../src/hfcache/api/indexed_mcp_reads.py),
[authenticated source-denial tests](../tests/unit/test_indexed_api.py),
[strict MCP profile tests](../tests/unit/test_indexed_mcp.py),
[real-file lifecycle tests](../tests/unit/test_read_database.py),
[contract regressions](../tests/unit/test_read_models.py).

[Read-role control separation](adr/decision-170.md#read-role-amendment-2026-11-13)
retains fresh file checks, transactions and budgets. Indexed requests retain
current health and capture fresh visibility cohorts. The fixed original health
SELECT and fixed parameter-bound qualified health SELECT omit unused SQLite
callbacks. The qualified read applies the captured cohort to each private storage
payload before returning its visibility bit. A fixed exact locator SELECT binds
the target, selected generation, immutable identity and reference membership.
Named Files and publication-pinned Detail can read target health and exact membership in
one fixed statement. Its logical health and locator rows are charged separately.
The caller checks the constructed locator against that cohort in the same lease.
Every general query on a cohort-bearing
lease installs that exact cohort first. Partial/reentrant installation remains
failed for the lease. Expired views retain no usable native/control/cohort
reference; healthy idle handles retain no previous lease cohort, memo, transaction
or deadline. Unsafe readers retire; failed native close retains handle/control
metadata and ownership while closing new admission. The accepted writer policy
remains unchanged.

[Checkpoint-role separation](adr/decision-170.md#checkpoint-role-amendment-2026-11-13)
keeps main strict authorization installed while one private maintenance handle
executes only fixed checkpoints on the same writer thread. It adds no application
write lane, reader lease or broader SQL permission. Threshold/result handling,
busy/queue/deadline bounds and actual-COMMIT guards remain. Unknown close retains
the exact handle and owner lock with admission closed: maintenance close may retry
after writer termination, while unknown main close requires process recovery.
A fatal-only process hold retains one registry entry per unresolved owner and its
fixed writable handles/lock, including failed construction with no returned owner
and collected caller/error references. No global cap or eviction may release an
unresolved entry or automatically release main uncertainty.

## Database-owned intent and jobs

The selected profile has this authority requirement.

- **`INV-025` — One selected application authority owns executable intent.**
  The database authority profile requires explicit drained/imported/verified
  selection. Missing selected state fails closed. Save versions product intent
  independently of Hub/storage availability; protected bootstrap remains separate.
  Admission atomically commits principal-scoped idempotency, immutable nonsecret
  specification, initial job/items and first event before acknowledgement.
  Configuration versions and once-resolved SHAs remain fixed for execution/retry.
  Legacy digests/receipts never become executable commands; permanent key closure
  and uncertainty survive import and retention. Workers cannot open SQL, select
  arbitrary host authority or widen private-verifier capability. Leases/epochs
  cannot prove external termination: reassign only after stopped-owner/fencing
  proof and exact publication/effect reconciliation. Cancellation is cooperative,
  terminal outcomes cannot regress and progress cannot invent success. Retain
  global archive exclusion, filesystem publication journals, consumer evidence
  and the fourteen read-only MCP tools. Restore pauses execution under a new
  execution identity until old owners/effects reconcile, preserving claim high-water.
  Downgrade cannot revive old writers.
  Native scoped peer and activation checks require a positive kernel observation
  of the original PID's exclusive flock on the enrolled inode. An inconclusive
  global lock listing permits a bounded fresh observation with the same
  identities. Contradictory ownership refuses immediately. These observations
  confer no authority to retire a process or release a reservation.
  A reused descriptor number only permits a bounded reinspection of the same
  legacy task under the same credentials. Host-search qualification still
  requires a complete inspection and retains all positively observed mounts.
  Imported schedules remain disabled pending separate operator transition.

Under scoped ownership, claim epochs remain globally monotonic. Each
sealed attempt retains its own immutable worker, target, archive and
repository grant. A different repository's later claim must preserve that
grant and its original process pin. Fresh reports and effect requests
require the active original grant. A mode change requires a drained
cohort and continuous original archive-lock custody. Native operator
approvals bind an observed revision to one original controller and
qualification. Their selected SQL reservation precedes receipt publication
and blocks new claims through durable completion on the original enrollment.
A restart observes this reservation even when its configured paths change.
Effect admission binds the original worker, frozen plan and remaining byte
charge to the sealed claim. The selected writer accounts for every potentially
shared capacity domain and the aggregate worker budgets before granting a
physical phase. Planning tickets grant no phase or write rights. A stopped
worker retains its charge through independent producer and target reconciliation.
The confined activation witness ties fresh PID 1 mount records to the live
kernel table of its originally qualified host namespace. Both full tables and
the original actor and guard checks must agree through each challenge.
An enrolled publication transfer must retain its original enrollment digest
in the immutable capacity proposal through attempt seal, backup and stopped
inspection. Preparation and Verify retain their original proposal shapes.
Orderly shutdown retains its control and worker reporting
channels until the handback is settled in global mode. See
[archive ownership](archive-ownership.md) and
[stopped-attempt recovery](recovery.md#recover-a-job-with-a-frozen-storage-target).

Guarded schema2 Sync intake checks saved entry/policy versions atomically and hashes
the complete request, while retaining existing schema1 frozen execution intent and
key compatibility. Matching bindings are observed before current-version checks.
Legacy uncertainty remains inspectable without becoming a gratuitous global block
on independently authorized database resource edits or jobs.

The protected selection barrier lives outside restored SQL state and binds the
selected generation/identity. Selected opens require an existing database; no
empty replacement or legacy fallback is permitted. Native admission freeze covers
product edits, new jobs/actions and schedules while admitted reports may drain.
The actual API lifetime instance lock fences startup during transitions. Protected
root host effects additionally require exclusion through both original protected
configuration and host-action lock inodes; a separate root maintenance qualification
covers those lanes without granting service workers root access. Missing originals
or uncertain helper presence hold the transition, never create replacement proof.
Legacy stores remain read-only historical sources after selection: no legacy runner or
new host effect may rewrite them; exact original observations remain available.
Restore rotates execution identity without resetting the claim high-water mark,
and holds every restored nonterminal job, even queued work with no recorded
attempt, until fresh external cohort fencing and artifact reconciliation resolve
its scope. Initial restoration retains the original local owner-lock device and
inode in an immutable native lineage row and verified backup identity. An equal
inode number on another filesystem is not the same lineage. Missing lineage in
an already migrated image refuses; existing owned state requires fresh maintenance
qualification to establish the row during its forward migration. Derived-only
stage1 upgrade remains under the normal exclusive local owner.

Controller lock loans come from the actual startup lock and the sole existing
SQLite owner in the selected process. Current owner lineage is checked in a
bounded read that ends before descriptor export. Custody checks reject fork
copies before inherited mutexes. Observed descriptor loss retains the actual
owner, holds new SQL admission and preserves truthful native transaction
outcomes. See the [owner loan tests](../tests/unit/test_authority_owner_loans.py).

Attempt replacement additionally freezes the approved unfinished-item selection;
prior checkpoints cannot authorize a different attempt. A partial original domain
result cannot become a whole-job original result, and aggregate reconciliation
cannot invent missing domain identity. Scheduler firing commits its exact nominal
UTC identity and due-to-job link with admission, using the real delegated principal
and a separate protected default-closed deployment gate. Editable schedule state,
controller resume and imported calendars cannot supply that qualification.

Contract: [durable jobs](jobs.md), [decision 168](adr/decision-168.md).
The explicit selected source profile and [maintenance procedure](database-authority.md)
require separately qualified installed bindings. Pure contract enforcement:
[lifecycle and immutable sync intent](../src/hfcache/job_contract.py),
[contract tests](../tests/unit/test_job_contract.py). Existing INV-001/014/023/024
remain effective for legacy configuration/admission/recovery and indexed reads;
this profile's explicit cutover is the only application-authority supersession.


Product resource enforcement: [appended normalized schema](../src/hfcache/library_schema.py),
[transactional controller service](../src/hfcache/library_state.py),
[protected REST resources](../src/hfcache/api/library.py),
[real SQLite resource tests](../tests/unit/test_library_state.py),
[actual authenticated TCP/outage checks](../tests/unit/test_library_api.py).
The deployment selection/recovery portions of INV-025 remain required for an
installed transition. The derived-index preservation recipe must never
replace saved authoritative configuration or its version/audit history.

A same-schema release selection for an evolved stopped writer binds both its
original cutover evidence and a separately approved complete logical digest.
The root-owned current backup must verify against the stopped database,
including committed WAL, while the original interlocks span publication.

Known credentials and recognized secret shapes are rejected before product SQL
commit, including folded normalized values. The controller holds registration
stable through COMMIT; refused units add no version/audit and do not poison later
work. Resource encoding refuses unsafe current data rather than rewriting typed
intent. [Real transaction/registration tests](../tests/unit/test_library_privacy.py)
cover queued registration, actual COMMIT fencing and late read collisions.
Immutable registry snapshots may proceed during that commit using the separate
short data lock; registration remains fenced and callback-bearing paths acquire
stability before data ([decision 169](adr/decision-169.md)).
Prepared resource responses also retain their encoding registry snapshot and
recheck it after the worker await before returning bytes. A withheld acknowledgement
does not roll back or rewrite an already committed resource version.
[Owner-control isolation](adr/decision-170.md) keeps submitted SQL units separate
from transaction and checkpoint authority. Missing control observations or failed
callback installation, removal or restoration close the writer and fail affected
or pending volatile SQL futures. Admitted durable jobs and outcomes are preserved;
existing uncertainty holds and reconciliation remain required. An affected actual
COMMIT may already be durable; use original-key or version observation to reconcile
its withheld acknowledgement. [Native writer-control tests](../tests/unit/test_writer_authorization.py)
cover strict preparation, fatal integrity loss and retained committed outcomes.

Job admission separates caller-request identity from frozen execution identity.
A successful guarded snapshot commit compares complete selected aggregates and
membership, managed dependency IDs, policy and protected target/bootstrap identity.
Exact existing bindings precede fresh policy/capacity checks. Queued-only coalescing
creates its own permanent principal binding. Explicit jobs-v1 requests cannot
reconstruct legacy missing/expired history into work. Model validation and privacy
fencing precede the atomic job/spec/items/binding/initial-event acknowledgement.


Indexed opaque cursor presentation must not randomly imitate recognized credential
shapes. The same bounded signed body/scope uses a URL-unreserved presentation,
with strict canonical compatibility for previous tokens. Raw credential and
sanitization checks remain effective; no cursor grants content entitlement.
[Decision167 refinement](adr/decision-167.md#opaque-cursor-presentation-refinement-2026-11-11)
and [deterministic service/transport tests](../tests/unit/test_indexed_cursor_privacy.py)
retain INV-024 and the fourteen-tool boundary.


Claimed SQL attempts retain the sole active workflow slot while uncertain. Exact
monotonic message acknowledgement, once-resolved SHA and original desired-revision
provenance survive reconnect. A complete current-Library catalog-label snapshot is
separate from frozen execution configuration and its fingerprint; partial metadata
never becomes whole-Library authority. Writer and offline verifier roles cannot
exchange Hub/SQL/host capabilities. Source components alone do not establish tested
deployment path/mount/descriptor isolation or authorize profile selection.

Progress is measured work, separate from integrity success and terminal outcome.
Exact byte counters and explicit unknown totals survive transport without numeric
rounding. Bounded coalescing cannot delay effect-bearing phase or outcome facts.
For an enrolled publication, the final content-read total combines the joined
spool hash reads with the independent cache hash reads for the same item.
Await joined producers and seal the original attempt's progress and callbacks
before its final outcome. A closed callback cannot change a completed outcome
or a successor lease. The original companion flock covers outcome or drain
acknowledgement.
Finite authenticated event observers retain no SQL/metadata lease across waits;
retention or execution-epoch gaps require authoritative resnapshot, never replay.
Prefix pruning preserves compact identities/outcomes and unexplained evidence.

## Storage target identity and placement

- **`INV-026` — Storage identity never follows desired placement.** Adopt the
  original archive as stable target `default` without rewriting bytes, sentinel,
  manifests or publication IDs. Controller ID, original archive compatibility
  anchor, target ID/UUID, immutable spec/provider/capacity-policy versions,
  resource version, desired/default state, actual placements and observed health
  remain distinct. Admission and retry freeze exact target/spec and relevant
  policy versions atomically with immutable intent. Names/default edits cannot
  retarget accepted work or old locators. Legacy clients remain original-target
  pinned; unsupported/ambiguous scope refuses. Desired destination changes never
  move/delete existing copies. Referenced target identity survives retirement.
  Registration is local SQL; separate typed bounded provider work proves approved
  NFS source/root, sentinel and hardlink/rename semantics before realization and
  mutation. Each required mount-table observation reads the selected kernel view
  afresh. Only complete identical bytes in the same parser mode can reuse a
  successful immutable parse within [decision 172's bounds](adr/decision-172.md#parsing-repeated-kernel-observations).
  Missing/aliased/overlapping/wrong bindings never fall back locally or
  initialize from missing identity. Disable/retire/unmount requires drained work,
  reconciled effects and proven stopped/fenced executors. Timeouts cannot prove
  blocked NFS I/O ended. The global profile has one mutation slot. A commissioned
  scoped issuer retains the original global lock, one effective executor per
  target and exclusive ownership of each mutating repository. Both preserve one
  SQL writer, consumer/whole-Library trust and fourteen read-only MCP tools. Distinct exports
  do not prove independent capacity domains. Backups/restore retain exact target
  references; unavailable evidence holds affected work, never substitutes a root.
  A qualified read groups observed copies by repository. Each locator binds
  the stable target ID, archive UUID, published subtree, exact publication,
  manifest digest and export-relative paths. The selected generation and
  current Library membership bind its paginated results. The same SHA on
  another target carries its own publication and verification evidence.
  Negotiated job admission seals each Library version's desired target or the
  explicit Verify target. A running attempt authenticates the original
  controller and the frozen destination separately. Its publication and
  verification checkpoints apply only to that target and archive UUID.
  Fresh NFSv4 physical evidence preserves both server filesystem ID components.
  A mounted first realization can abort before validation only with positive
  prelaunch control-flow evidence, the original registered controller's drain,
  the enrolled cleanup program and a fenced, physically absent mount. A possible
  validator launch retains custody. The failed SQL result and original journal
  acknowledgement precede lease release. See [decision 186](adr/decision-186.md).
  Each mutation must reestablish the identity in the frozen inventory's scheme.
  An explicitly approved native validator can retain a first-mkdir EROFS for
  an already identified original only after rechecking its named, held ancestry,
  sentinel and absent reserved name. The validation remains unavailable.
  Server read-only qualification requires separate matching server policy.
  A fenced, one-name pre-Library export probe records the writer syscall
  against the approved direct source, client and full NFS volume. Archive
  adoption and validation still require separately proven archive identity.
  An independently installed portable fixture binds its package and NAS
  installation receipt to a separate client observation of the exact direct
  mount. Its storage identity, sentinel and executor drain require live proof.
  Registered native initialization requires the complete protected
  three-role program enrollment, a selected owner on schema 18 through 22, and fresh
  policy-scoped readiness of the original registration. An existing-child
  terminal refusal binds the original stopped pre-mkdir creator and the
  separately stopped release of its same parent control mount before SQL
  durably acknowledges the failed result. Preserve custody for unclassified
  effects or partial initialization.

The administrator's Storage and Library views bind a fresh profile to the
selected controller and original archive UUID. Saving registration or desired
placement writes only local SQL. Explicit provider and job actions carry their
own version preconditions and observation identities. Opening a saved
publication follows its observed target and publication ID.

Contract: [Storage targets](storage-targets.md), decisions
[171](adr/decision-171.md), [172](adr/decision-172.md),
[173](adr/decision-173.md), [174](adr/decision-174.md) and
[175](adr/decision-175.md), [176](adr/decision-176.md) and [177](adr/decision-177.md).
[178](adr/decision-178.md) specifies additional per-process payload controls.
[179](adr/decision-179.md) retains the authenticated manager epoch and atomic
unit references without relaxing actual kernel/cgroup drain requirements.
Both preserve the invariant's existing confinement and authority requirements.
Rootless original-lock donation binds a single protected startup attempt to
the selected boot, controller, selection and epoch. Each projected phase
requires the kernel sender pidfd of the original broker even when both
process IDs are hidden in the API namespace. The confined helper lends the
original API peer only to its independently selected broker generation. A paused
selected rootless API offers its original locks only when the verified release
enrolls the archive and the original private helper binding stays current.
A protected system-manager broker may verify helper birth and cgroup through
two pinned read-only procfs descriptions while retaining the live socket peer.
Manager enrollment binds the original protected grant to that helper generation,
the actual broker, selected API pidfd, host PID and mount namespaces, and both
original lock inodes through completed registration. A disposable release can
select its separate fixed custody directory only through the original grant's
deployment digest and indexed runtime. Its actual helper-view grant parent,
mount and named grant remain pinned through the transfer. Each live peer and
original-name validation uses a fresh independent observation under the
absolute transfer deadline. Aggregate helper authentication precedes the
two-second transfer interval and remains bounded by its original inspection,
request and grant clocks. The qualified notice binds the original attempt and
transfer expiry. The donor checks those and its own deadline before sending.
Once the listener receives both authentic kernel descriptions, it retains them through a packet or final-validation refusal until explicit retirement
after intake closes. Returning a registration transfers retirement to its caller. The separate
registration bootstrap compares original manager-supplied host namespace
descriptions to the actual process and thread and grants no mutation lease.
An ambiguous descriptor send keeps both original loans. Registration alone
cannot start checkpoint or effect processing.
[Decision182](adr/decision-182.md) joins fresh stock observer evidence to
the broker's actual host endpoint, projected kernel objects and donated OFDs.
The API authenticates the marker helper's connected stream against the fixed
helper domain and the stock writer's own kernel MCS range before accepting the
helper's measurement of the root-published marker.
The protected stock manager supplies the broker with the selected helper's
two read-only proc descriptions over the authenticated channel before the
grant. The confined `observe-stock-peer` companion independently authenticates the
actual API and opens its eight canonical proc leaves read-only. Both relayed
groups bind to the same API pidfd and selection and go to the original stock
observer. Each original descriptor must match the canonical name and inode
measured in the companion's procfs. The observer rechecks its opening-view
identity on each read. PID 1 supplies the fixed namespace, deployment and
host lock-table descriptions through the reviewed units.
The broker requires the original API exit and both current lock names for
retirement.
Installed native issuer loader paths follow only the exact manifest pinned by
protected approval. The July profile requires the named native test-unit approval
and keeps eight fixed files, two exact aliases and the captured cache. The
June systemd NSS profile requires that named approval and captures its ten
fixed files, three exact aliases and cache, including the dynamic account
lookup module and its libcap dependency. Every executable mapping must join
a captured file identity or a permitted kernel mapping. Prior
manifest and operator payload profiles retain their fixed paths and authority.
The named test-unit approval also selects a fixed, cancellable pre-connect
publication deadline. Every wait rechecks the protected named ancestry. Before
connect, the first eligible socket inode stays pinned. The stop signal wakes
publication waits and prevents the first descriptor offer if it has not started.
Original owners survive until the joined registration worker has settled.
The private Root fixture assembles one prospective runtime from the same
protected bootstrap and named issuer listener. The original registration
precedes receiver start. A drained receiver does not retire original registered
locks or retained manager, store and kernel owners.
The original archive's initial read-only checkpoint supplies a retained
physical identity anchor. The complete context includes that anchor and
preserves the original claim. The ordinary outcome still requires full
validation and independently proven stopped custody.
[180](adr/decision-180.md) requires a distinct positively attached privileged
helper cohort and original-lock survival through broker/supervisor failure;
manager metadata alone supplies no containment or stopped capability.
[181](adr/decision-181.md) separates protected pre-Library operator fixture
provisioning from ordinary Library grants. Actual fixture lease, captured plan,
shared kernel slot, durable effects and exclusive empty-owned creation are
required; no fake original, empty inventory or privileged HTTP bypass follows.
The two-binding site archive payload requires one complete approved export
pair and charges both bindings to their common capacity domain. The captured
plan and the binding index identify the sole export for each dispatch.
The physical parent slot/name ledger survives wrapper close/reopen and refuses
recreated pathname generations; fork copies refuse before inherited mutexes.
Fixture journal phases and copied proc/mount facts remain data. Unknown owned
closes preserve unresolved ownership, and no current admission or stopped/mount
custody can be reconstructed from history.
Distinct native fixture recovery requires independently qualified old process
and source, kernel-confirmed metadata-only freeze, transfer of the same original
OFD, a second exclusive recovery pin shared across recovery IDs and the genuine
local underlay. Its fixed helper uses the same physical parent and consumed
cleanup budget. Actual new-helper fence/EOF and independent durable absence
precede old-controller retirement. Recovery never reconstructs an original SDK
completion or ordinary Library grant from parsed history.
A failed native initial capture requires actual independent transition exclusion,
same-OFD custody and failed-actor fence before a one-use native continuation may
qualify its exact preserved first-record hardlink pair and fresh physical capture.
Both numbered records count toward the unchanged event limit; the remaining
helper budget stays bound to the original attempt. Inert sidecars, new wrappers
and metadata-only retirement cannot grant or reset that authority.
The original pin remains held through actual absence and original-controller fence.
Post-effect reconciliation distinguishes an acquired NFS root from a remaining
kernel mount and independently proven absence. Only original actual dispatch,
joined/fenced helper, output EOF, known descriptor closure and retained pin
permit this metadata work. Uncertain ownership remains held. No capture fact,
Ready/adoption authority or cleanup budget is invented; captured and reconciled
mounts share bounded cleanup and independent durable absence before pin release.
Pure identity/lifecycle enforcement: [contracts](../src/hfcache/target_contract.py).
SQL resources and immutable admission scope are enforced by
[storage authority](../src/hfcache/storage_schema.py),
[resource state](../src/hfcache/storage_state.py) and
[job scope](../src/hfcache/storage_job_schema.py). Adoption rejects unsupported
secondary legacy target identities/evidence without rewriting them; normal
unselected original-target history remains preserved. For metadata disable, the
stop witness is the joined accepted command and its exact native outcome, rather
than exit of an idle worker process. Host unmount requires a separate freshly
fenced helper, the exact disabled-target drain and an absence check that confirms
the original exposed local underlay. Ordinary managed unmount retains the
original global archive lease through the durable selected SQL ACK, receipt
retirement and removal of the old manager slot. A refused unmount may retire
only its own receipts if the original gate stayed closed, no possible-effect
event exists, the helper and its streams are fenced, and fresh mount and manager
evidence proves the old binding remains owned. Each resource/provider/transport
activation requires corresponding implementation and observed integration
acceptance. Host authority remains in the protected current owners.

Protected optional archive subdirectories never change the deterministic target
mount domain or the original adopted root. Their policy version/digest is frozen
into accepted work. Initialization requires distinct protected permission,
target/spec/UUID confirmation and fresh empty-owned proof. All writable semantic
probes require successful expected-sentinel validation first, including common
preflight; failed identity cannot be followed by diagnostic writes.

Provider requests use the same sole SQL authority and one global execution lane.
Deferred seals retain complete principal-scoped immutable admission; legacy
placeholders never become commands. Reserve bounded future outcome capacity at
admission. Uncertain ownership remains active, and terminal updates require a
live stopped-custody capability. Startup, maintenance, backup and restore must
retain provider claims/effects before a matching migration/profile can activate.

Retain private physical-owner history across unavailable, unmounted, disabled and
retired targets. New execution binds a complete selected SQL owner snapshot
atomically to its immutable claim; unknown original or possible effects never
become empty inventory. Canonical data, approved bindings and readiness grant no
host authority. Private native identity publication requires matching actual
compound custody. Final identity, outcome, health and lane transition are atomic;
held admission permits only exact retained-owner metadata completion.
The [private codec](../src/hfcache/storage_provider_inventory_codec.py) and
[SQL inventory](../src/hfcache/storage_provider_inventory.py) enforce the data
boundary; [codec tests](../tests/unit/test_storage_provider_inventory_codec.py)
and [SQLite tests](../tests/unit/test_storage_provider_inventory.py) exercise it.
