# STG-001: Define target identity, lifecycle and compatibility

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [DBJ-010](dbj-010-state-stage-acceptance.md) |
| Owner | Codex, authorized stage-3 implementation |

## Outcome

Specify what a storage target means across configuration, jobs, metadata and consumers.

## Required context

DBJ-010; `paths.py`, storage preflight and sentinel models; `docs/storage-requirements.md`, `docs/consumers.md`, configuration/security/schema contracts; current provider/helper boundaries.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Inventory every singleton archive-root/UUID assumption in services, DTOs, caches, reports, worker messages, clients and UI routes.
2. Define target ID/spec version, expected archive UUID, binding, lifecycle, desired/default state and per-target observed health; distinguish controller and target identity.
3. Define placements and admitted target snapshots, old-copy retention and legacy v1 behavior pinned to the original adopted target.
4. Specify approved-share registration and explicit new-empty-target initialization separately from NAS provisioning; retain mount/sentinel and whole-library trust requirements.
5. Allocate ADR/contract amendments for target-local layouts and provider privilege without relaxing global mutation exclusion.

## Acceptance criteria

- Every singleton assumption has an explicit migration or compatibility disposition.
- Target rename/default changes cannot change publication or admitted job identity.
- Existing versus new-empty root handling and retired-target semantics are unambiguous.
- User tasks remain register/select/sync, with implementation details progressively disclosed.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update architecture/configuration/storage/consumer contracts and the planned Storage targets human guide structure. Inventory misleading singleton documentation before editing it.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

The table records observed package acceptance; exact commands and source/evidence
identities are retained below. Later feature activation remains separately required.
Use real SQLite/process/storage boundaries where the procedure requires them; mocks
do not prove those properties. Full details are in the
[testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Required procedure | Result | Evidence |
| --- | --- | --- | --- |
| Unit | Add identity/lifecycle/DTO negative fixtures including wrong UUID, duplicate names, invalid bindings and ambiguous legacy scope. | passed | Final focused3:238 passed in27.67s, including target identity/strict version/lifecycle negatives; exact commands below. Initial collection/style failures retained. |
| Integration | Map real legacy database/archive fixtures into one adopted target and check unchanged identity digests. | passed | Existing schema12 adoption seam in test_target_contract.py: real SQLite reopen preserves target UUID plus sentinel/manifest/payload bytes and inodes. Target-resource migration remains STG-002, not claimed here. |
| Functional | Walk two-target registration and destination-change user scenarios with precise no-move/no-delete expected results. | passed | Contract scenario walkthrough below defines exact expected results, no-move/no-delete and refusal cases; no implemented UI/provider journey is claimed. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed | Documentation alignment passed228 human documents/35 helpers; canonical guide and disposition table reviewed independently. No page/history retirement. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | Gate2 --with-build:13830 backend/16 build cases and3 locked installation profiles; actual outer0. Fresh source/drain verification passed. Web acceptance omitted here and mandatory at integrated stage closure. Gate1 interrupted, not passed. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated 2026-11-14 on clean main `ca22614`; DBJ-010 is completed and the
selector was empty. Root is the sole versioned writer; three read-only audits
cover control-plane identity, read/client/UI identity and provider/environment
boundaries. No later task is started until this dependency is evidenced complete.

Scope: inventory and explicit migration/compatibility dispositions; target identity,
lifecycle, placement/job snapshot and provider contracts; human guide structure,
affected ADR/invariant amendments, executable identity fixtures and validation.
Mutable receipts live in `.scratch/stg-001/`. No production-data access or mount,
NAS, security, deployment, publication or schedule changes. The supplied two test
exports authorize only bounded constrained-provider work on owned fixtures, after
actual client binding and prerequisites are established. Distinct exports share one
NAS and are not evidence of independent physical capacity.

Next: finish singleton inventory against actual schema12 and typed-worker sources,
then amend normative contracts before implementing identity validation. Required
checks remain not_run until observed; no stage acceptance is claimed.

## Completion evidence

Accepted 2026-11-14 as a contract/pure-validator package, delivered in this local
commit. The current selector routes to STG-002 as next eligible, not yet started.
All retained earlier next-step/running statements below describe their original
checkpoint and are superseded by this completion. Stage3 remains active/unaccepted;
no resource/provider/UI activation or actual NFS acceptance is claimed here.

Reviewed baseline `ca22614c4f33e356ec1062e0022aca3266c35174`; frozen final source
has1,245 runtime/test/human/router files, manifest SHA256
`9568dbf27d5c1a10cb5f7eba9e078501be616438c6691e2b7d589c18030f65d9`.
Mutable agent records are excluded from that identity. Final independent review
found no blocking contract/inventory findings. The existing archive layout, durable
JSON and all twelve migration texts are unchanged. New INV026 and ADR171/172,
predecessor amendments and human dispositions accompany pure strict target values.

Actual `rtk proxy scripts/check.sh --with-build` ran21:06:34–21:55:52UTC and
returned actual outer0. All13,830 backend cases passed (52 expected opt-in
exclusions) in2,844.51s; all16 wheel smoke cases passed in53.19s. Locked base,
server and server+mcp wheel installation/import/help/version checks passed. The
built wheel contains the exact frozen target_contract.py bytes. The strict web
flag was not requested for this no-transport/no-asset contract package; the script
explicitly reports web acceptance omitted. STG-008 still requires the full strict
web/build gate and all actual authorized two-share/provider and feature drills.

A fresh independently reviewed verifier `e5c1b4880260d2a0e7ba0aa0401119c19796585351762f939e6edf6ac20cd911`
ran only after the tool observed actual session67330 exit0. It passed exact full
source-set/kind/bytes/mode (including special bits), adapter and outer PID/start
termination checks,251 fixture scopes and the stdin-configured known HTTP worker
absence check. This covers s1h, external .stg1tmp and249 direct provisioning/native/
HTTP fixture roots; in-process web005 profiles are covered by pytest termination.
No source was edited during gate2. Staging the five new files during the installation/smoke phase changed no
frozen bytes; index equality is checked before local delivery.

Exact final verification command:

```bash
rtk proxy .venv/bin/python -I -S -B .scratch/stg-001/verify_gate2.py --output /home/tyler/Projects/hfcache/.scratch/stg-001/gate2/final-verification1.json
```

Evidence in `.scratch/stg-001/gate2/`:

| Receipt | SHA256 |
| --- | --- |
| Actual gate result | `c94780d25fe1cb72be559a1bb7e2e6c6df00698944597594eeb05afb8af744d1` |
| Full gate log | `c4f6a67aeb717efadf96d5bb569b7c6128ef4b36c33f7f01310b4201dec4c40f` |
| Actual outer-exit observation | `37e65735619c1f4537cca92a2275468df6ce8c878cecc423d16e8e6705d4316f` |
| Fresh final source/drain proof | `67930375317e25473af0a8542f938b6b4671a2129932aadd1d1982ff577a714b` |
| Wheel/new module equality | `aed2329bbf76458c445efaae130684d50af87f6f5324c6bf7d8c7c42b6717749` |
| Final verifier static review | `141dadcf9eacca2b96d68d6db8861fdf6fbc62aadec09913b181f3aca8eff36c` |
| All1,245 staged runtime bytes/modes match frozen source | `b268173d5ef173144b61fdb9cfb230befe17088e959f4083eded133e1180c35b` |

Focused3 passed238 tests in27.67s on the same final runtime bytes. The existing
real SQLite adoption/reopen seam leaves sentinel, manifest, publication identity,
payload bytes and inode identities unchanged. The contract scenario walkthrough
has explicit expected no-move/no-delete outcomes; no built target UI is yet present.
All initial style/collection failures, supplemental probe failures and interrupted
gate1 remain explained below. No failed result was relabelled or fixture reused.

No new runtime dependency, durable public format, authority cutover, concurrency,
MCP tool or production access was introduced. Actual NFS bindings remain unproved
until the constrained provider and approved test policy exist; available sudo is
not permission to bypass that boundary. Later task acceptance and eventual rollout
still require their own observed evidence. No push/publication/deployment, NAS
configuration, production mount/security change, production-data initialization or
schedule activation follows. Stages4–5 remain draft.

## Singleton inventory and explicit disposition

Audited actual `ca22614` with read-only independent control/read/provider lanes.
The draft source map predates stages1/2: the actual baseline is twelve checksummed
migrations, SQL-owned intent, sealed admission, typed attempts, protected selected
schema markers and owner-device backup lineage. No accepted migration is edited.
The following is this task's canonical inventory; runtime changes are assigned to
later dependent packages, not claimed implemented by contract types.

| Surface / current files and symbols | Migration or compatibility disposition |
| --- | --- |
| `read_database.MIGRATIONS`, `controller.archive_id`, `read_projection_schema.targets` | Append migrations; retain original UUID as compatibility anchor distinct from controller ID. Preserve `default` stable ID; replace enabled-default-only constraint safely with references/triggers intact. |
| `catalog_generations`, `placements`, `publication_evidence`, reports and health tables | Preserve immutable evidence/keys; per-target generation heads replace singleton selection for new reads. Keep original generation as legacy view. No destructive reimport. |
| `config.StorageConfig`, `job_bootstrap`, `database_policy.FrozenDatabasePolicy` | Original root/UUID/bootstrap digest remain protected anchor. New specs resolve through protected approved provider roots; collect exact target/policy witness without filesystem access in SQL. |
| `library_schema`, `library_models`, `LibraryState.capture` | Add versioned desired destination without rewriting historical entry rows. Schema1 saves/interchange remain original-target scoped; version new placement-aware resources. Actual copies remain separate. |
| `job_models.FrozenLibraryIntent/FrozenVerificationIntent`, `job_state`, `job_admission_sql`, `job_schema` | Preserve schema1 JSON/digests and principal key seals. New version atomically captures exact target/spec/provider/capacity-policy and Library/policy versions. One target per job; mixed-target scope classified refusal until explicit atomic group protocol exists. |
| `job_attempt_schema`, `job_recovery_schema`, `job_recovery`, `job_outcome` | Replace literal-default constraint through appended migration; retain immutable job/attempt/retry target joins and one global active-workflow index. Claims must distinguish drain from new admission; retries preserve spec. Recovery/outcomes use exact admitted root. |
| `job_protocol.ControllerBinding/AttemptScope`, `job_ipc`, `job_controller`, `job_worker`, `job_execution`, `job_worker_bootstrap` | Separate controller/execution handshake from per-attempt target snapshot. New closed message version rejects target/UUID/spec mismatch. Materialize only exact protected provider context; workers receive no SQL/host authority. |
| `job_schedule_schema`, `job_schedules`, `authority_import` | Migrated schedules stay disabled. New schedule versions have explicit scope and snapshot target at admission; no default retarget of accepted firing. |
| `authority_runtime`, `authority_selection`, `AuthorityImport._schema/identity` | Selected schema marker requires exact migration checksums. Forward schema upgrade needs drained protected maintenance requalification; append-and-open alone cannot bypass the old marker. Preserve authority generation/lineage/provenance. |
| `authority_sources`, `authority_schema`, old JSON stores/handles/dispositions | Preserve original-target byte/digest provenance and permanent historical uncertainty. No remap to new default and no executable reconstruction. |
| `database_backup_models.DatabaseIdentity`, `database_backup` | Retain original UUID/controller/bootstrap/schema/owner-device fields; cover all new target/spec/placement tables and root separation. SQL backup is not payload/mount/host/NAS backup. |
| `database_restore._artifact_review`, `database_admin`, `database_restore_schema` | Replace one-root review of all effects with exact target/spec enumeration. Missing/unavailable evidence holds affected work. Preserve restore fencing; old binaries refuse multi-target authority absent explicit compatible export/reconciliation. |
| `paths.ArchiveLayout`, `metadata`, `catalog_storage` | Keep one complete coherent layout and anchored no-follow reader per target. Existing durable relative paths and bytes remain unchanged; never join beneath a mutable global root. |
| `storage.MountEntry/describe_mount/mount_problems`, sentinel reader, `preflight.storage_checks` | Extend actual mount evidence with source/root/mount identity and approved binding comparison; preserve NFS, sentinel and semantics before probes/effects. Reject physical aliases, overlapping/duplicate roots, copied sentinel on wrong export and absent mounts. |
| `storage._run_probe/same_filesystem_problems/CapacityFacts`, `archive` | Keep owned target-local link/rename probes and cleanup evidence; no silent copy. Capacity-domain seam independent from export count. Exact nonempty adoption differs from explicit empty-owned initialization; missing sentinel grants nothing. |
| `locking`, attempt active index, verification lane | Keep original local global lock and one workflow across all targets; no concurrency increase. |
| `host_models.HostBinding`, `host_policy`, `host_protocol`, `scripts/host-helper.py`, helper unit/CIL | Existing fixed original-target status and closed helper authority remain unchanged. Separate provider with protected allowlist/deterministic paths, typed bounded requests; no privileged HTTP or widening helper caps/network/archive access. |
| `container-service`, `hold-readonly-guard`, `install-container-release`, systemd mount/API/verifier scopes | Retain original profile/guard evidence. New managed bindings require versioned protected runtime and actual host/executor namespace qualification; no production mount or profile change during source implementation. |
| `services/queries`, `services/catalog_queries` | Legacy filesystem reads stay original-target pinned. New target reads use explicit contexts; no default-following reconfiguration. |
| `read_models`, `read_projection`, `read_ingest`, `read_health`, `read_health_source` | Version single-target DTOs; validate target UUID against target authority. Per-target collection/promotion/cleanup/health with bounded outside-HTTP workers; preserve last usable observations on outage. |
| `services/indexed_catalog/indexed_repository/indexed_reports`, `indexed_wire_models`, `catalog_query_models` | One logical repository with target-qualified actual/current/retained copies and variants. Report run IDs and archive UUID remain target-qualified; no cross-root search on miss. |
| `services/indexed_queries`, `indexed_cache`, cursors | New keys bind target/UUID/spec/generation or bounded explicit aggregate placement cohort alongside controller/cohort. Fresh health stays outside cache. Old opaque identity remains original scope. |
| `api/indexed_reads`, `api/app`, `ui_models` | Keep v1/schema2 compatibility anchored to original. Negotiate explicit target-aware routes/profile/bootstrap; distinguish controller session from original UUID and per-placement observations. |
| `services/mcp_queries`, `api/indexed_mcp_reads`, `mcp_tools`, `mcp_catalog_tools` | Exactly fourteen read-only tools. Version target-qualified arguments/results inside existing allowlist; no target-management tools or new ACL claims. |
| `client`, `client_indexed`, `client_runs`, `client_catalog`, `cli_client`, `client_config`, `client_metadata` | Preserve old expected-UUID pin and original scope; new negotiated contract separates controller/target and checks exact page/cohort/spec provenance. No storage fallback. |
| `examples/mcp-client.py`, `examples/copy-revision.py`, locator DTOs | Add target to MCP page binding on activation. Retain stdlib verifier and single-ref copy rules. Pair target/export with explicit published/archive-relative bases; never infer root from target name or HTTP. |
| `web/src/api/{identity,client,bindings}`, bootstrap, `state/indexed-observation` | Separate controller session from placement context; add omitted target ID to observation joins plus new spec/cohort. Regenerate contracts using exporter. |
| Web Library joins/state, repository state/routes/bookmarks, report and administration views | Keep one repository URL; qualify exact-copy selection by target. Old bookmarks resolve original only. Desired selector separate from retained copies/health; name never authority. |

## Contract and documentation disposition

New INV-026 and decisions171/172 define target identity/placement and separate
provider privilege. Amend167/168 and141/165 in both directions; preserve169/170,
AD-17, FS-01–04/19/21–23 and existing native/rootless/whole-Library/fourteen-tool
boundaries. Pure `target_contract.py` adds no execution/mount/SQL capability and
no public/durable format activation; later packages must provide those proofs.

| Human owner | Disposition and reason |
| --- | --- |
| `docs/storage-targets.md` | Create canonical register/test/select/drain/disable guide and exact identity/provider reference; explicitly disclose legacy-only installed capabilities and refusal until versioned activation. |
| `docs/README.md` | Add administrator navigation to canonical guide. |
| `docs/architecture.md`, `docs/invariants.md`, ADR index and167/168/141/165/171/172 | Update architecture/identity rules and retained predecessor amendments; no historical deletion. |
| `docs/storage-requirements.md` | Qualify coherent filesystem per target and packaged original-target example; preserve exact export/permission/capacity rules. |
| `docs/configuration.md`, `docs/schemas.md` | Define original bootstrap compatibility and target resource extension, unchanged JSON paths/bytes, append-only SQL and explicit selected upgrade. |
| `docs/consumers.md` | Qualify selected published export and exact placement locator; preserve verifier example and server read-only requirements. |
| `docs/security.md` | Add approved binding/provider boundary; preserve existing helper confinement and metadata trust. |
| API/MCP/client/server/jobs/recovery/web guides/examples | Retain current runtime instructions in this contract-only package. Inventory above assigns versioned updates with each dependent implementation; no unsupported endpoints/commands are presented as usable. |

No human page is retired or consolidated. Link/headings and exact local fixture
commands are checked below; real share/provider examples remain unverified pending
provider implementation and approved privilege path.

## Observed prerequisites and failed attempts

Read-only host audit: `hfcachewriter.lab.cross.solutions`, UID/GID1000 with no
effective capabilities, SELinux Enforcing. Production `/srv/hfcache` remains
untouched. The existing helper unit permits only SETUID/SETGID and AF_UNIX,
denies IP and archive access; it cannot be repurposed as a mount helper.
`rtk proxy timeout 12 showmount -e nas.lab.cross.solutions` exited1 with
`clnt_create: RPC: Program not registered`; this is not proof of missing NFSv4
exports. Client source syntax, permissions and test bindings are not yet proved.

The user supplied NAS paths `/mnt/tank/huggingface-archive-test-1` and
`/mnt/tank/huggingface-archive-test-2`; neither is assumed a client mount path or
empty archive. Provider policy, exact mount binding, owned fixture boundaries,
capacity/cleanup and real semantic/drain/unmount checks remain prerequisites for
actual NFS evidence. Both shares use one NAS, not independent capacity proof.

Capacity preflight `rtk proxy df -h . /tmp` observed only349MiB Home and484MiB
RootFS available. Do not launch a full gate until bounded fixture capacity is
secured. Prior fixtures/evidence are inventoried read-only; no unexplained cleanup
is authorized or performed. Lossless verified compaction of explained owned native
pressure payloads is being prepared with fresh inactivity and lock proof.

Initial focused validation failed before test execution because pytest strict
warnings reject `itertools.product` as non-Collection parametrize input. Corrected
to a tuple. Initial Ruff found five local style issues (Yoda comparison, control
constants, raw regex, nested context); corrected without changing intended safety
rules. Preserve these failures; subsequent results must be separately observed.

### Contract scenario walkthrough (2026-11-14)

| Scenario | Required result and implementing boundary |
| --- | --- |
| Register approved A and B, each existing valid archive | SQL saves distinct IDs/specs immediately; asynchronous provider tests exact binding/UUID/semantics. No NAS creation or implicit initialization. Resource/provider integration belongs to STG-002/003. |
| Register same UUID, case-fold name, equal/nested source or path-shaped ID | Pure contract fixtures reject static duplicate/unsafe inputs; provider additionally rejects physical/DNS aliases. No local fixture is called NFS evidence. |
| Desired destination A to B while A has a publication | New Library version points to B; A's actual publication and locator persist. Before Sync B is desired-only. Later Sync admits B exactly and publishes a separate actual copy; no byte movement or old-copy deletion. Resource/execution/read/UI implementation belongs to STG-002/004/005/006. |
| Rename A or select B as new default after accepting job A | Frozen spec bytes remain equal; retries and legacy v1 remain A/original respectively. Default affects no saved/admitted scope. Pure tests cover identity; actual worker/SQL drills remain required. |
| Disable with queued/running/uncertain accepted work | Drain first; new admission closes, accepted work remains frozen. Disable/retire/unmount refuses until reconciled drain and actual stopped proof. Timeout supplies no such proof. |
| B is unavailable while editing intent or reading A | DB edits and indexed A reads remain usable; B copies retain stale/unavailable observations. Required real provider/outage checks are later acceptance, not claimed by the walkthrough. |

This is an exact expected-result contract walkthrough, not a built UI or actual
provider success claim. STG-001 deliberately activates no SQL resource, transport,
provider or UI surface. Its real SQLite test exercises the existing schema12
adoption seam and proves sentinel/manifest/payload bytes and inodes unchanged
across reopen; target-resource migration itself remains STG-002 validation.

Independent review corrected numeric host parsing (`999.999.999.999`, noncanonical
IPv4 and single-number forms), required permanent original-target identity in the
registry, bounded the option tuple and included protected provider-policy
version/digest in snapshots. The guide explicitly states implementation status.
The ADR table layout was corrected; no old ADR was renumbered or removed.

Read-only privilege follow-up `rtk proxy sudo -n -l` exited0 and showed NOPASSWD
availability. Do not invent a generic sudo blocker. No dedicated storage provider
was present at five conventional executable/library/policy/unit paths checked;
that is not an exhaustive installation search. Actual NFS tests still require the
implemented constrained provider and protected policy, not a direct-mount shortcut.

### Capacity disposition and observed result

Before long validation, Root and independent provider audit reviewed fresh bounded
lossless compaction script `e13597b5ba15998ebd4eb96a659a2c0c0dd7059323eae08b875fcfd72d99b02e`
and exact manifest `8ac0403b08ca8a9b18bc10ca227a8c8ebf62d99b18506e45599f7c7e147ebde2`
under `.scratch/stg-001/capacity/`. Exactly78 explained `NativePressure`
`native-pressure/measured-bytes` payloads in `.scratch/dbj-009-faults/.scratch`,
`.scratch/g16/p1` and `.scratch/g13/p1` were archived serially, totalling
5,111,808,000 logical bytes. No `/tmp`, database, WAL/SHM, control, outcome,
credential, lock, directory, source or production file was removed.

Each action acquired both original lock inodes, proved exact stopped-process scope,
validated no-follow ancestry/inode/metadata/xattrs and known deterministic content,
fsynced gzip/PAX with full original metadata, read full CRC and independently
restored all bytes/mode/owner/ns-mtime/default-xattrs/hash before durable verification
and exact unlink intent. Every action exited0/PASS; Root rechecked78 archive hashes,
absent originals and retained original lock inodes. These are lossless archived
fixtures, not unchanged runnable fixture trees: original payload paths/inodes/ctimes
are now historical evidence and are not recreated. Failures would have stopped
without bypass or retry; none occurred in these78 actions.

Actual command for each index0–77:

```bash
rtk proxy /home/tyler/Projects/hfcache/.venv/bin/python -I -S -B .scratch/stg-001/capacity/compact_native.py --manifest-sha256 8ac0403b08ca8a9b18bc10ca227a8c8ebf62d99b18506e45599f7c7e147ebde2 --index <index>
```

Per-index logs, verified-before-unlink, unlink-intent, metadata and result receipts
remain in that directory. Root rollup SHA256
`358cd1723820024118328161a916a5d5f421f05988f4b939e8274a04fdaa7be1` passes.
Observed Home availability after archival was4.4GiB; RootFS stayed484MiB.
Fresh gate/build temporaries therefore use an explicitly owned Home fixture root,
with backend basetemp inside checkout and wheel smoke outside, never `/tmp` old
evidence. Capacity is monitored rather than assuming historical gate footprints.

### Interrupted first gate and strict-version correction

Frozen source1 for gate1:1,245 runtime/test/human/router inputs, baseline `ca22614`,
manifest `.scratch/stg-001/gate1/source.json` SHA256
`15d6ad83c12fdeaecfa6c766aae4e25bd6566cdf35dd95cf826dc7d30034137b`.
Actual `rtk proxy scripts/check.sh --with-build` passed lock/sync/format/lint/types
and documentation, then Root interrupted the exact owned pytest cooperatively with
SIGINT after a supplemental probe found `Literal[1]` accepts bool/float values.
No source was changed while that gate was running. It exited2,186 tests passed,
52 opt-in deselected,67.83s; not a successful gate. Log SHA256
`9e800ed2069506db26c16f0bff44d7ae730e6c44cd94a3ce51012ee4b0667d8a`.
Command/result/process/stop receipts and all fixtures remain under gate1 and
`.scratch/s1g/p1`. A fresh exact fixture-scope stopped-process proof follows the
cooperative pytest exit; no forced kill, fixture deletion or accepted-work
reclassification was used.

The provider version now uses the existing strict `SchemaOne` validator; negative
bool/float regression cases accompany it. This is a bounded contract correction,
no new public/durable format or execution path. Initial raw `python` supplemental
probe failed to import the uninstalled project; the same probe through locked uv
then reproduced bool/float acceptance. Preserve both attempts rather than claiming
the first as a negative result. New gate must use a new owned basetemp and source
manifest; gate1 evidence cannot qualify changed bytes.

## Gate2 pre-completion handoff (retained history)

STG-001 remains in_progress and selected; no commit or later task activation yet.
Gate2 runs in unified execution session67330. Read
`.scratch/stg-001/gate2/gate.log` and `result.json` (when present), or resume session.
Exact command `rtk proxy scripts/check.sh --with-build`; unchanged script, private
uv adapter adds only unique owned pytest paths and logs its original argv. Adapter
SHA256 `297222ec894a8b5321a98559d97c179a6c3b78f73f7f6e7a1777588954130082`.
Backend basetemp `.scratch/s1h/p1`, later wheel smoke
`/home/tyler/.stg1tmp/b2`, TMPDIR `/home/tyler/.stg1tmp`. No other gate/support/test
semantics are changed. Full source manifest has1,245 runtime/test/human/router
inputs excluding mutable agent records, SHA256
`9568dbf27d5c1a10cb5f7eba9e078501be616438c6691e2b7d589c18030f65d9`.
Independent final review and midrun identity check found no changed inputs or
blocking findings. As of21:10UTC gate reached archive tests without reported
failures; this is progress, never a completed gate claim.

Latest focused command (actual238 passed in27.67s):

```bash
rtk proxy uv run --locked --extra server --extra mcp pytest -q tests/unit/test_target_contract.py tests/unit/test_job_contract.py tests/unit/test_read_projection_schema.py tests/unit/test_preflight.py tests/unit/test_archive_init.py --basetemp .scratch/stg-001/focused3
```

Logs focused1/2/3 preserve232/236/238 successful cases respectively on their
corresponding source revisions. Earlier unit1 collection failed; corrected unit2
passed55 before further regressions were added. `ruff format`, `ruff check`,
`pyrefly check` and `python scripts/check-docs.py` were run through the locked
server+mcp uv environment; gate2 redoes required checks on its frozen input set.

Next: observe gate2 completion, preserve any failures and handle them without
waiving checks. Verify unchanged source/support and exact fixture drain before
claiming acceptance. Record final result/hashes/actual commands, review diff,
complete STG-001 and deliver one green local commit under current workflow. Then
read only the next eligible STG-002 and supporting sections, update selector and
continue implementation. No stage3 acceptance/clear selection until STG-008's
required strict web/build plus actual authorized two-share checks pass. No push,
publication, deployment, production-data, NAS/security changes or schedules.

Independent post-action read-only verification found no capacity discrepancies:
all78 result/stream hashes, all5,111,808,000 payload bytes, metadata/CRC and
verification/unlink-intent links pass; all156 original lock metadata/lineage/xattrs
remain exact. Compressed archives total12,479,968 bytes. The original compaction
SCOPES do not cover gate2 fixtures; final drain proof MUST override scope to both
`.scratch/s1h` and `/home/tyler/.stg1tmp`, and separately observe exact outer gate
completion (a repo-cwd checker has no fixture prefix in argv). Actual live outer
identities sampled: wrapper Python3630206, rtk3630209/start90176538 and its bash
3630210; uv3630286/start90177643, pytest3630289/start90177649. Revalidate identities
rather than assuming PID absence or lock availability establishes termination.

### Exhaustive-surface inventory addendum

A second independent source sweep covers root/UUID/target expressions across
`src`, `web/src`, `scripts` and `packaging`, plus implicit layout/cache ownership.
The exact170 expression-bearing path index is retained in
`.scratch/stg-001/singleton-source-paths.json`, SHA256
`bec4a79d41fc0704ea0a5d20374e995721ec1eb4f2cba653a30d10c628c27d5c`.
The following names previously implicit engine/adapter boundaries explicitly.
No additional implementation or supported command is activated by this inventory.

| Additional singleton surface | Explicit migration/compatibility disposition |
| --- | --- |
| `services/commands.py`, `services/requests.py`, `services/candidates.py`, `cli.py` | Legacy command/root/init/candidate flags stay original-bootstrap pinned. New jobs materialize exact admitted target contexts; no arbitrary init paths or mutable installed candidate root as target selector. |
| `sync.py`, `transactions.py`, `reporting.py`, `retention.py`, `recovery.py`, `repair.py`, `quarantine.py`, `purge.py`, `publication.py`, `verification.py`, `hashing.py` | Keep journal/report UUIDs, relative paths and immutable publication identities. Every caller supplies one coherent target layout/UUID; recovery/deletion/repair/verification and cache cleanup never search another target by run/SHA. |
| `hub.py`, `paths.py` cache properties, `sync.py` and `repair.py` cache paths | Canonical Hub and repair caches remain target-local, with exact source containment/inode proof. No cross-target cache links/reuse. Host-local HF_HOME/HF_XET_CACHE stay separately protected runtime caches, not placement or independent-capacity identity. |
| `verification_executor.py`, `verification_protocol.py`, `verification_worker.py` | Standalone verifier is a separate root/UUID/receipt/socket boundary. Legacy stays original-target pinned; target-aware requests need closed versioning, exact target binding and qualified confinement. Preserve offline/secret separation. |
| `catalog_capture.py`, `catalog_cards.py`, `catalog_refresh.py`, `catalog_refresh_models.py`, `catalog_models.py`, `card_models.py`, `services/card_queries.py`, `catalog_extractors.py` | Capture/refresh/card reads use exact target layout/UUID and publication/digest binding. Keep supplemental bytes unchanged and qualify outer SQL/transport placement. Same repo/SHA never licenses cross-target presentation reuse. |
| `read_collection.py`, `read_reconcile.py`, `read_hints.py`, `read_health_schema.py`, `read_ingest_schema.py`, `services/indexed_support.py` | Qualify source ownership, policy, scope roots and refresh hints by target. Existing RefreshHint describes only adopted target. Bounded workers retain blocked ownership; hint B cannot install A evidence or widen cleanup. |
| `job_observation.py`, `job_observation_models.py`, `api/durable_jobs.py`, `client_jobs.py`, `scheduled_client.py`, Web durable-job observation/state | SQL observation is controller-owned; result UUID is frozen target identity. Preserve old wrappers/events/results/handles at original target. New DTOs bind target explicitly across reconnect/retry/default changes. |
| `authority_models.py`, `authority_fencing.py` | Preserve original compatibility UUID/bootstrap digest, authority lineage, role interlocks and lock inodes. Target witnesses extend schema/restore qualification without granting controller fencing authority. |
| `api/{commands,command_models,maintenance,maintenance_models,configuration,intent_activation,intent_routes,intents,operations,models}.py` | Legacy root-bearing maintenance/configuration/recovery stays original-target scoped, preserving receipts/history and SQL-ownership refusals. Add target resources through a separate versioned contract, never widened old stores/routes. |
| `host_configuration.py`, `host_peer.py`, `host_actions.py`, `host_actions_models.py`, `api/{host_authorization,host_actions,host_status}.py`, Web maintenance/configuration/resource-session/authority/operation-registry state | Retain protected original-target host bindings and receipts. New targets grant no helper/schedule/host authority. Distinguish original diagnostics from target resource state, retaining principal/session fences. |
| `models.py`, `config_models.py`, `client_models.py`, `wire_models.py`, `wire_registry.py`, `wire_audit.py`, `api/ui_serving.py`, Web API types and wire generated/contracts/semantic binders | Preserve strict legacy/durable validators; register versioned target DTOs and regenerate contracts with semantic/bootstrap/result binding updates. wire_registry response profile default and wire_schema Pydantic default nodes are not target identities and must not be mechanically replaced. |
| systemd srv-hfcache mount/automount, API/verifier/sync/verify/helper units, client/scheduled-client examples | Fixed paths and UUID pins remain original-target examples. Additional managed mounts need independently qualified provider/runtime bindings. Review RequiresMountsFor and writable namespace paths explicitly for startup/outage behavior; registration cannot alter confinement/masks/helper denial. |
| `scripts/{install-release.sh,install-container-release.py,container-service.py,hold-readonly-guard.py,hardening-probe.py,check-container-worker.py}` | Preserve fixed profile detection, mounts, masks, guard proof and owned probes. Extend qualification only through protected target-aware artifacts; no production host change from source implementation. |
| indexed benchmark/isolation and web indexed/read/auth/functional fixture scripts | Retain singleton fixtures/attribution. Add independent two-target/source-denial/binding checks with activation. Passing singleton checks do not prove multi-target isolation or actual NFS. |

One compatibility detail for the resource implementation: a legacy edit cannot
silently reset an existing nonoriginal desired placement through an omitted field.
An unrepresentable target-aware scope must classify/refuse under the existing
original-target pinning rule. Preserve the old request's immutable binding when
observing retries; never infer a new destination from current defaults.
