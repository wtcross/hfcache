# Changelog

This file summarizes user-visible changes, compatibility and rollback constraints.
Installation targets 0.1.0 and 0.1.1 were not releases.
Use the [selected database artifact compatibility table](docs/deployment-centos-stream-10.md#selected-database-artifact-compatibility)
before selecting an upgrade or rollback artifact; package version and schema
number alone are not compatibility proof.

## 0.3.13 — Unreleased

- An enrolled managed provider can withdraw a newly mounted target when the
  original controller confirms a prelaunch abort. The failed operation retains
  its own physical absence evidence. This requires matching controller, broker
  and version 2 cleanup approval. [Provider recovery](docs/storage-provider.md#abort-a-first-realization-before-validation-starts)

- Register an approved share in **Administration → Storage targets** and choose
  its destination in **Library**. Sync and Plan check the saved entry and
  destination before admission. Existing publications keep their locators.
  [Manage storage targets](docs/storage-targets.md)

- Read the Library across storage targets with the target-qualified metadata
  profile. Each repository lists its desired destination and observed copies.
  A copy's locator identifies the target, published export and exact manifest,
  including when another target is offline. [Read a saved copy](docs/consumers.md)
- Submit Sync and Plan against saved Library destinations and Verify against
  an exact target, revision and publication through the v3 job resources.
  Accepted jobs and retries retain their original target and storage spec.
  Legacy jobs and clients remain pinned to the original archive.
- The selected SQLite upgrade to schema19 preserves existing job and
  publication identities. Keep the verified schema18 preimage and matching
  maintenance release for rollback. See the
  [upgrade procedure](docs/database-operations.md#upgrade-a-selected-schema18-owner).
- A stopped stock rootless installation can select the new release after
  publishing its schema19 database. The installer verifies the original
  cutover and both upgrade backups before switching the release.
  [Stock upgrade procedure](docs/containers.md#stopped-selected-stock-upgrade)
- Native installations can render optional systemd units for the publishing
  worker, offline verifier and stopped-worker recovery observer.
  [Worker installation](docs/jobs.md#render-the-optional-centos-service-fragments)
- The optional vLLM serving helper now publishes on `127.0.0.1` by default;
  wider exposure requires an explicit `--publish-host`. The consumer guide
  documents image pulls, GPU access, host IPC, SELinux relabeling and a
  digest-pinned image pattern before the command, and labels the model-specific
  store setup as a worked example. [Consumer serving](docs/consumers.md#serve-a-verified-local-model-optional)

## 0.3.12 — 2026-11-23

- Allow a helper-enabled guarded rootless API to verify a genuinely absent
  database authority marker through the original protected directory and
  startup lock. Install the matching host helper, launcher and application
  together for this startup check. An existing marker continues to close the
  legacy API. Archive and database formats are compatible with 0.3.11.

## 0.3.11 — 2026-11-23

- Fix stock rootless registration when SELinux denies the first read of mount
  flags on the projected tmpfs descriptors. With the updated host policy the
  receiver can check those flags. If the check is denied, a refusal still
  requires the original receiver, publisher and observer to confirm that the
  API holds both original locks.
- Archive and database formats remain compatible with 0.3.10.

## 0.3.10 — 2026-11-23

- Give the stock rootless helper time to authenticate the running API before
  starting the two-second transfer of the startup and SQLite owner locks.
  Enrollment still expires with its original grant.
- Report a refused registration when the receiver closes intake before
  authorizing a transfer and the observer confirms that the API still holds
  both locks. A successful registration still requires the receiver to verify
  both original file descriptions.

## 0.3.9 — 2026-11-23

- Fix stock rootless owner registration when systemd gives the protected
  publisher a private procfs mount. The observer can identify the API's
  original process descriptors across the two mount views and verify its
  ownership of the original locks against the host lock table.
- Support a compatible release upgrade after the selected SQLite database
  has accumulated new records. The operator can approve the current
  database digest and a fresh backup destination. The installer verifies
  the full stopped database and retains both the new backup and the original
  migration backup.

## 0.3.8 — 2026-11-23

- Fix startup of a database-authoritative writer when its credentials directory
  grants search access. The API can verify the named administrator and worker
  credentials while directory listing remains disabled.
- Fix rootless registration mount inspection under enforcing SELinux. The
  optional stock policy lets the helper traverse container directories. It
  checks the projected registration directory against the original host bind.

## 0.3.7 — 2026-11-21

- Fix stock rootless startup when SELinux assigns the API container an MCS
  category pair. The API authenticates the helper's socket peer against the
  security level of its own confined connection.
- Fix the stock observer's mount-table and file-descriptor checks on hosts
  with no-follow process metadata traversal. The helper can now verify the
  enrolled broker's process label under enforcing SELinux.

## 0.3.6 — 2026-11-21

- Fix stock rootless registration on systemd versions that treat `%i` in
  `OpenFile=` as literal text. The publisher and confined helper open the
  process metadata for the selected helper and API. The receiver and observer
  verify the descriptors against the original processes before accepting
  custody of the API's two locks.
- Correct the SELinux rules for PID 1 to mount the publisher's private runtime
  directory and for the publisher to send its readiness notification. Document
  systemd unit labels and backup-directory access during SQLite migration.
- Add `upgrade-selected` for a stopped stock rootless writer. The installer
  compares the selected database, including committed WAL, with its verified
  backup and holds the original locks while switching releases. The archive,
  database authority and paused schedules retain their identities and state.

## 0.3.5 — 2026-11-21

- Add opt-in local SQLite observations for Library, repository details and metadata
  reads, with bounded background collection and explicit freshness and coverage.
- Share indexed queries through versioned REST reads, matching reader clients and
  the fourteen read-only MCP tools. Library uses one composed indexed response.
- Keep exact publication provenance visible while archive access is unavailable.
  Cold or over-budget queries return a classified refusal.
- Implement database-owned Library resources and durable job admission, server
  discovery, measured progress and typed REST/CLI/browser observation components.
- Bound safe recovery to frozen intent and SHAs, preserve original versus
  reconciled outcomes, and add keyed cancellation and historical failed-item
  retry. Desired calendars retain disabled imports and a separate protected gate.

Indexed setup requires matching read profiles and supported local SQLite storage.
The legacy profile retains file-backed configuration and JSON operation stores.
Archive publication and recovery retain their existing filesystem contracts. Follow the [read-index guide](docs/database-operations.md) for
enablement, preservation and return to legacy reads. Binary rollback uses its
preserved compatible configuration and paired client/UI artifacts.

The optional database profile imports Library configuration and job history into
local SQLite under a protected maintenance freeze. The stock rootless profile
can enroll the original API startup and database owner locks with a confined
host broker. Registration pauses job execution and leaves the legacy verifier
stopped. A separately installed native provider can prepare enrolled storage
targets. Existing publication paths, archive identifiers and manifests persist.

Preserve both legacy operation stores and verify the complete SQLite backup
and import before selecting database authority. A selected schema 17 owner
requires a matching release. Returning to legacy authority requires a complete
export and reconciliation of jobs and archive effects under the protected
downgrade barrier. See [database authority](docs/database-authority.md) and
[stock rootless registration](docs/stock-rootless-registration.md).

## 0.3.4 — 2026-11-05

Restore recognition of the exact successful committed prune-journal sequence
written before container cleanup was added in July. Original journal bytes stay
unchanged. New writer ordering and all unfinished/unknown refusals remain strict;
no format, permission or dependency changes.

## 0.3.3 — 2026-11-05

- Correct original-request review for larger valid journal histories. Enumeration
  and reading receive separate accounting, with an explicit1024-journal limit
  and unchanged1MiB per-file/8MiB total metadata limits. Unfinished, malformed,
  unknown and over-budget history still refuses retirement without replay.
- Document the protected whole-host-history provisioning needed by review even
  when schedules and host-control permissions are disabled.

No durable or wire format, dependency or permission changes.

## 0.3.2 — 2026-11-05

- Explain why jobs are unavailable with accessible readiness information and
  actionable recovery controls. Bounded automatic recovery reads the original
  request; it never automatically resubmits a job.
- Preserve original request handles and historical uncertainty. Explicit reviewed
  retirement installs a permanent disposition before another submission; unknown
  history remains unknown. Browser recovery records migrate without losing handles.
- Support protected immutable guarded-readonly/manual-writer siblings and confined
  rootless writer roles. Offline activation, full executor drain and independent
  protected authority are prerequisites; selecting an artifact alone grants no writes.

New disposition1/browser2/runtime2/manifest2 formats require capable readers.
The exact0.3.1 predecessor refuses incompatible state/admission; rollback uses
matching capable guarded artifacts and preserves dispositions, operation stores,
credentials and original lock inodes. Archive/configuration/receipt formats are
unchanged. See [recovery](docs/job-recovery.md) and
[writer transition](docs/deployment-centos-stream-10.md#manual-writer-transition).



## 0.3.1 — 2026-11-02

No archive, configuration, API, operation or receipt format changes. Browser
drafts remain in memory; no draft persistence or operation replay is added.
Preserve original handles and target-compatible helper/configuration bindings
through rollback.

- Require an explicit decision before reloading a dirty configuration draft.
  Preserve prepared edits and visible form values during pending or failed reads;
  replace the complete draft only after a successful current response, including
  responses with the same base. Stale confirmations and responses cannot discard
  newer edits or override authentication invalidation and uncertain outcomes.
- Bring Library search and results into the initial desktop and mobile viewport
  with accessible disclosures and compact summaries. Preserve hidden filter
  values, validation recovery, applied versus unsubmitted filters, bookmarks,
  keyboard access and incomplete-coverage warnings.
- Reuse compatible facets only after a fresh main catalog read proves the
  required authority, archive, policy and generation bindings. Ordinary compatible
  pagination uses at most four GETs; initial loads, changed filters, Refresh and
  incompatible evidence still obtain fresh facets. Bounds and exact joins remain.

## 0.3.0 — 2026-11-02

This version packages the web interface, REST API and read-only MCP server
under an immutable version.

Rollback to 0.2.2 requires its preserved server configuration:
that strict server rejects the newer `basic`, `web` and `host_helper` fields.
Keep a compatible observer for any newer unresolved outcome and never remove
archive or private records to force an older reader to accept them. See
[observed compatibility](docs/web-ui/migration-and-rollback.md#compatibility-and-backups).

The protected rootless helper binds either supported fixed account home to its
deployment index, preserving existing container stores during migration. Older
strict helpers refuse the added home field; retain their matching bootstrap and
index for rollback. Runtime and archive formats remain unchanged.

- Remove the superseded interface source and documentation from the repository;
  keep shared runtime safety and retained-code attribution.
- Add an authenticated Library, exact model/dataset publication details,
  Operations, Maintenance and Administration through the existing shared Caddy
  endpoint. Static assets ship with the API; no separate frontend server or
  runtime Node installation is required.
- Display bounded archived README presentation and sanitized source with exact
  publication provenance, inert code, blocked media and explicit unknown/refused
  states. Browsing never captures content or fetches payloads from the Hub.
- Provide structured configuration/tag drafts, exact validation and sizing
  review, guarded application and separate original private-outcome observation.
  Preserve stale-draft conflicts, historical tags and archived publications.
- Preserve original job handles and bounded reports through reload/reconnect,
  with no automatic replay or job cancellation. Native host controls require
  independently proven authority; guarded rootless denials remain explicit.
- Pair immutable UI/backend/helper artifacts and document actual old-client,
  durable-state and rollback limits. Keep unsupported/newer records, previous
  artifacts and compatible observation of unresolved outcomes; rollback never
  grants permission to delete evidence or weaken confinement.
- Add build, provisioning, validation and migration guidance for the web profile.

## 0.2.2 — 2026-10-20

- Client error handling retains classified launcher, API and domain failures
  alongside original operation keys and IDs across interrupted observation.
  Uncertain execution blocks another submission; recovery authenticates and
  observes the original operation without replay.
- Candidate preparation retains each validation/preview/confirmation result and
  reconciles captured exact bytes before further action. Bounded ASCII framing
  avoids NUL-triggered text-channel disconnects. Installed confirmation
  gives PID1 a pipe and uses a bounded local collector, preserving SELinux
  confinement, original process statuses, the configuration lock and backup.
- Manual full jobs use the fixed REST client and fresh protected host permissions.
  Run reports use authenticated paged REST reads; optional journal diagnostics
  remain independent. Read views distinguish failed, partial, unavailable and
  known empty results, and diagnostics separate browser, selected-release and
  API identities.
- The Unix HTTP adapter treats empty writes as a no-op, preventing a late empty
  end-of-message write from closing a valid response's socket prematurely.
- Optional normalized configuration tags and current versus
  last-observed provenance are separate from operational policy and immutable
  publication/integrity identity.
- Local search, facets, exact catalog detail and variant pages share bounded
  REST, base-client/CLI and five additional read-only MCP tools. Technical
  predicates match one supported complete primary variant; unknown coverage
  remains explicit. MCP now exposes fourteen read-only tools. Static
  GGUF/AWQ/GPTQ and dataset declarations execute no code.
- Sync/repair capture and writer-only keyed offline refresh store independently
  atomic supplemental records. Reads never fetch, open model payloads or refresh.
- Old durable evidence stays byte-compatible. New tags, directory and refresh
  kinds have observed target-specific compatibility limits; retain backup/state/
  handles and actual executor drain. See [discovery rollback](docs/discovery.md#guarded-rollback-and-backup).
  In particular, the predecessor 0.2.1 binary refuses explicit configuration tags
  and its strict client refuses new refresh routes. Preserve a target-compatible
  configuration and compatible observation of retained new operation kinds;
  rollback never authorizes deleting supplemental metadata or receipts.

## 0.2.1 — 2026-10-18

- Service images use pinned UBI 10 micro with authenticated portable Python and
  verified executable/Red Hat CA donors.
- The confined direct-PID1 worker creates its AF_UNIX listener and announces
  readiness before API startup, correcting the rootless private-worker connection
  limitation in 0.2.0 without weakening SELinux confinement.
  Native strict named-FD3 activation remains separate.


## 0.2.0 — 2026-10-18

**Breaking change:** operational CLI commands require the authenticated REST API;
there is no local execution fallback. Reader installations need no archive mount,
archive policy, Hub credential or optional server framework.

- Authenticated REST provides bounded metadata, exact publication/report identity,
  typed keyed jobs, maintenance previews/applies and operation observation. Default
  JSON output and explicit results retain exact terminal server Envelopes.
  Complete inventory collection either finishes within finite budgets or fails
  visibly. Validated keys and accepted IDs remain visible in quiet mode.
- Independent strict client/server settings, fixed reader/writer capabilities,
  verified HTTPS/Unix transport and protected credential sources separate API
  authority from Hub access. Candidate syntax validation is separate from
  compatibility with installed authority; API previews cannot install policy.
- Durable local receipts and scheduled observer handles preserve keys across lost
  acknowledgement, restart and finite wait windows. Observation loss does not
  cancel work; startup and retries never automatically replay uncertain jobs.
- One bounded execution lane serializes mutations. Actual verification holds the
  archive lock through scope, hashing, report and catalog merge, and delegates to
  a peer-checked private no-IP/no-credential executor. Diagnostics and confirmed
  initialization use the same authority checks; initialization is disabled by
  default and never occurs during startup or recovery.
- Optional standalone FastMCP exposes exactly nine read-only metadata tools with
  bounded typed projections and exact source-bound pagination. It uses a distinct
  whole-archive MCP-reader credential. No jobs, Hub fetch, integrity verification,
  resources/prompts, OAuth provisioning or artifact transfer is exposed.
- Native activation and rootless Caddy/API/worker/client deployment profiles are
  separate. Fixed host clients use protected local API settings and approved
  host interfaces. Exact candidate/base guards preserve privileged atomic
  installation and backup.
- Structured execution correlation and nested secret redaction support concurrent
  metadata requests. Small server event-page limits drain within existing finite
  budgets without losing terminal results or reconnect handles. Consumer export
  and durable archive formats remain compatible.

**Rootless compatibility limit:** 0.2.0 cannot connect from the API container
to the private worker under the supported SELinux policy. Rollback to 0.2.0
restores this limitation unless separately corrected.

Rollback retains the independent guard, original lock inodes, both operation
stores, scheduled handles and reviewed manager bindings. A retained native
0.1.10 tree is not an automatic rootless rollback target. Base and REST-only installations
remain supported independently of MCP. HTTPX/HTTPCore and optional transport
packages use the locked dependency closure.

## v0.1.10 — 2026-09-14

Completed journals unrelated to selected quarantine entries no longer block
cleanup solely because they use an older checkpoint sequence. Selected source
publications and their recovery proofs still require full validation, and
unfinished work and unsupported records still refuse cleanup. No archive
formats change.

## v0.1.9 — 2026-09-14

Quarantine cleanup also accepts valid early download journals that have no
publication ID, once committed recovery proves their rollback. The runbook
documents immediate recovery of proven empty staging after an explicitly
authorized sync interruption, preserving cached downloads for restart. This
supervised exception leaves the configured age threshold and automatic
recovery policy unchanged. Durable archive formats remain compatible.

## v0.1.8 — 2026-09-14

Recovered staging can now be cleaned with explicit transaction IDs through
`quarantine --dry-run` and `quarantine --apply`. Cleanup requires terminal
publication and committed recovery evidence, refuses unfinished transactions
and unknown content, and removes only empty directories or files freshly
verified against a retained current publication. Anchored filesystem operations
protect the deletion boundary; interrupted cleanup can be safely retried.
Original journals, published models, and durable JSON formats remain unchanged.

Rollback to 0.1.7 preserves the three-revision policy and existing archive
formats; it simply lacks the new cleanup command.

## v0.1.7 — 2026-09-14

`storage.maximum_revisions` now defaults to three. Explicit five-revision
policies remain valid. Adopting three on an existing archive requires validated configuration and repeated
reviewed prune rounds, preserving the current revision and manifest audit
evidence. Retention ordering and durable JSON formats are unchanged.

Before rolling back to an older binary, restore an explicit
`maximum_revisions = 5`. That restores the older policy, not deleted revisions.

## v0.1.6 — 2026-08-23

Private and gated Hub repositories can now be archived through the explicit
`hub.token_mode = "required"` policy. Required mode fails before Hub access
when its credential is unavailable, verifies the configured account identity,
and distinguishes an unaccepted gate from the public-only scope refusal that
remains in `disabled` and `optional` modes. Operator runbooks cover the same
restricted-repository workflow.

## v0.1.5 — 2026-08-15

Repositories intentionally removed from configuration can now be deleted with
an explicit, dry-run-first, transactionally recoverable `purge` command.

- `purge` accepts explicit whole-repository selectors or `--all-unmanaged`,
  refuses configured repositories, and deletes one complete repository per
  durable transaction. Unknown content is preserved rather than broadened into
  the deletion scope.
- Cache revisions are removed only through `huggingface_hub`; complete
  publication references, trees, and manifests are tombstoned atomically.
  Original manifests and one purge-reason record per revision remain under
  `audit/pruned/`.
- Pre-commit recovery restores every revision with references last;
  post-commit recovery keeps the consumer-visible removal and finishes audit
  and trash cleanup.
- `PurgePlan` is a new schema-version-1 durable shape and
  `operator_requested_repository_purge` widens the prune-record reason. The
  0.1.4 reader accepts completed purge journals in `status` and
  `recover --dry-run`, and can re-add/sync the purged SHA using the archived
  manifest. Its generic prune-record parser rejects the new reason literal.
  Therefore **roll back to 0.1.4 only with no purge transaction in flight**;
  use 0.1.5 for direct purge-record inspection.

## v0.1.4 — 2026-08-11

Large archives no longer leave the Hub idle for days while one repository is
hashed. One repository download now runs ahead of the serial hash/publication
path, using the existing four-worker global budget, while hardlink publication
carries proven same-inode digest evidence instead of rereading every byte.

- Queue-wide admission, per-transfer capacity rechecks, serialized cache
  mutation, deferred retention, and ordinary publication journals preserve the
  single-writer and recovery contracts while downloads overlap hashing.
- New `repository.queued`, `hash.started`, and `hash.completed` events make the
  WAN-idle hashing phase and its progress explicit in journald.
- Sync and verification units bound page-cache pressure with `MemoryHigh=4G`;
  absolute dirty-page limits keep the writeback share reclaimable. Operations,
  storage requirements, loopback quickstart, public-repository and developer
  documentation describe this resource boundary.
- A failed run report may retain warnings observed before a later failure.
  This is a schema-version-1 field-combination widening: **rollback to 0.1.3
  only when the newest sync report uses an older-valid combination, or after a
  later compatible 0.1.4 sync supersedes it.** 0.1.3 rejects a mixed
  failed-plus-warning report as `HFVER007`; `status` silently falls back to an
  older readable report (`docs/deployment-centos-stream-10.md` §14).

## v0.1.3 — 2026-07-27

The health headline cannot go quiet: an unparseable `refs/current.json` — the
one file a consumer must read — is now a durable `HFVER008` finding at exit
`40`, where 0.1.2 reported the archive clean.

- `Finding.commit_sha` and `OutstandingFailure.commit_sha` widen to nullable,
  guarded to exactly one shape, with no `schema_version` bump. The finding
  persists in `catalog/verification.json`, degrades `status`, and clears only
  when a `verify --full` re-reads the reference.
- **Rollback rule:** return to 0.1.2 only with no null-SHA finding
  outstanding — 0.1.2 reads such a catalog as everything-`unverified` and
  **not** degraded, silently losing the degraded signal. A clean
  `verify --full` clears it first (`docs/deployment-centos-stream-10.md` §14).
- The crash-injection suite is named for what it holds
  (`tests/unit/test_crash_injection.py`), and the failure matrix's module
  list is asserted against the matrix itself rather than maintained by hand.
- Architecture §7.4 reconciled doc-to-code on `cleanup_deferred`: nothing
  ever recorded that checkpoint, and a prune journal carrying it is now
  refused as `HFTXN002`.

## v0.1.2 — 2026-07-27

First release. The writer syncs public model and
dataset repositories pinned to resolved full commit SHAs, SHA-256 hashes
every new object before publication, publishes hardlink trees by atomic
rename behind an atomically replaced `current.json`, retains five revisions
per repository and prunes the sixth, verifies offline against immutable
manifests, repairs without letting corrupt bytes become the expectation, and
recovers every documented interrupted-transaction state — or stops and says
why.

Consumer export enforcement, storage snapshots and replication, second-client
isolation, boot persistence and maintenance-calendar coordination require
operator verification for each deployment; see the deployment guide.
