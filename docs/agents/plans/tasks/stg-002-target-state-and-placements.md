# STG-002: Implement target state and placement resources

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [STG-001](stg-001-target-contracts.md) |
| Owner | Codex, authorized stage-3 implementation |

## Outcome

Make named destinations and desired placements durable without conflating them with observed copies.

## Required context

STG-001; stage-1 target-aware schema, DB-owned configuration/audit and job admission; existing library/revision/publication models.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Add authoritative target/spec/health/provider-binding and placement policy resources with optimistic versions and immutable historical IDs.
2. Adopt the original target in a checked migration without changing its sentinel or publication paths. Require one explicit default for new entries while preserving old admitted scopes.
3. Implement create/edit/disable/retire lifecycle with conflict checks for pending jobs, existing placements and active provider operations; no cascading artifact deletion.
4. Capture target/spec versions in jobs and store actual publication placements independently of desired destination.
5. Include capacity-domain metadata for later shared budgeting without adding advanced placement policy to the normal form. Keep legacy clients pinned or fail explicitly.

## Acceptance criteria

- Database migrations preserve every existing publication and command's target meaning.
- Two placements of one revision remain distinct and can be queried without duplicate repository identity.
- Disable/retire respects active references and accepted work; deleting a target row cannot erase history.
- Saving a destination does not perform mount, sync or deletion effects.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update configuration/API/schema references and human destination-change instructions. Describe actual versus desired copies in the Library guide with a small synthetic example.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

The procedures below are planned requirements, not executed tests. Add test cases to
the existing appropriate suites, then record their real file paths and exact commands.
Use real SQLite/process/storage boundaries where the procedure requires them; mocks
do not prove those properties. Full details are in the
[testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Required procedure | Result | Evidence |
| --- | --- | --- | --- |
| Unit | Test resource versions, unique IDs/default rules, target lifecycle and non-cascading relationships. | passed | Corrected source7ad411/1270: complete strict gate13978backend passes; storage/schema/scope/lifecycle models included. Three real HTTP fixture regression cases also passed14625. |
| Integration | Run migration and concurrent target/placement edit tests on real DB fixtures with active/historical jobs. | passed | Real schema12→14/schema4→14, selected upgrade interruptions, old-history/backup/restore tests passed in full suite. Actual CASv2ceb69fexit0 races placement and accepted-original-target rename with queued SYNC/cancelled PLAN, one success/one409 each, exact jobs/specs/events/scopes unchanged across original-lock reopen. |
| Functional | Use the API to change destination while work is queued and confirm the accepted job remains bound to its original target. | passed | Three-prefix real TCP storage journey and full native real-API families passed. Current six DB journeys include CLI/watch/progress/frozen retry/cancel,14MCP tools, reopen/real restore holds at both prefixes; all native lifecycle assertions verified. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed | Full strict documentation alignment plus wire/export/semantic/type checks passed. Human-page dispositions below retain legacy recovery/consumer contracts; API/config/schema/Storage targets/Library instructions updated with A/B example, INV026 and ADR168/171/173/174 maintained. No human page removed. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | Exact full strict command actual18654exit0, native0, all28phases; frozen7ad411/1270 unchanged before/after.13978backend,5051unique combinedweb/95files,16builtbrowser, actualzoom,3lockedwheelprofiles, all5realAPI families and16build cases pass. Final audit .scratch/stg-002/resume-native-gate-2/final-acceptance-audit.json; every failed earlier attempt retained. |
| Remaining database/build validation | Run the complete six database UI/REST/CLI/MCP journeys and all16 build-marker cases on the frozen source with actual process closure. | passed | Current full gate six DB journeys at web-read-fixture-azlk_dzu passed all native completion/worker/API/SQL/control/browser/Caddy assertions;16build cases passed in51.13s. Independent audit SHA dff2120b binds57native artifacts across14profiles; expected recovery reader30 remains distinct from successful workers. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated2026-11-14 after completed STG-001 local commit
`0336a90` and clean main. Stage3 alone remains active; stages4–5 draft. Root owns
versioned integration and human/contract records; independent read-only lanes first
review selected-authority upgrades, REST/resource boundaries and bounded fixture
capacity. Parallel coding, when assigned, uses isolated worktrees with exact file
ownership. Mutable receipts/assignments live under `.scratch/stg-002/`.

Scope: append-only checked target/spec/provider/health/desired-placement authority,
original-target adoption with unchanged archive/evidence identities; optimistic SQL
resources and lifecycle/ref guards; exact job target/spec capture and queryable
actual copies independent from desired destination. Preserve principal idempotency,
one SQL owner and one archive execution slot. No mount/realization or payload move,
delete or initialization from Save; actual provider/executor/read/UI activation
remains in dependent packages. API acceptance must exercise destination changes
while prior work is queued, with exact original target/version binding retained.

Before implementation, settle migration/FK/check/trigger strategy against actual
schema12 and protected selected-marker upgrade path. Define an honest unbound or
protected-approved adoption representation; never invent an NFS source while the
original root is unavailable. Legacy v1 stays original pinned and refuses edits
that cannot represent existing nonoriginal desired placement. Update affected
configuration/API/schema/Library guides and any actual ADR amendment together.

Capacity preflight after STG001 gate leaves Home about1.3GiB and RootFS484MiB.
Do not launch another long gate without renewed bounded capacity/cleanup planning.
STG001 source2 fixtures and outcomes remain retained with observed drain proof.
Lossless archival of explainable inactive fixture payload/database families may be
prepared for review; no unexplained deletion or production access. The supplied
NFS exports remain untouched and unproved as client bindings; no direct-mount
shortcut around the constrained provider is authorized.

Historical next step at activation: read affected schema, resource/admission and
authority-maintenance contracts before coding. That work is complete; the final
checkpoint below and current validation table own the next action and status.

## Completion evidence

Completed source/owned acceptance2026-11-16, delivered in this local commit. Final1270-input source identity `7ad411f56f62b1c35bfc0cc0ddb5832b605e5b657859571e47509e252cc4c8a6` includes the exact tested runtime/contracts and two repaired HTTP test fixture roots. All28strict phases passed in actual18654 with native/outer0 and source equality. Final audit SHA256 `7f23a35707a6efebc642b9a644b648acc52c789ba9275fa227230bfa8c9132f7` at `.scratch/stg-002/resume-native-gate-2/final-acceptance-audit.json` binds the actual command, counts, log/result,57native lifecycle artifacts and accepted-target CASv2. Tested source is rechecked in final-source-before-commit-1.json. Exact failed attempts, source/model/wire/migration/backup compatibility evidence, fixture correction, human-page dispositions and resource-profile limitations remain below.

Local delivery only. STG-003 is next eligible after this commit; Stage3 remains unaccepted. Actual NFS/provider, target-aware execution/reads/browser destination selection and integrated safety/acceptance remain dependent packages. Production mounts/data, NAS configuration, deployment/publication/push and schedule enablement were not performed or authorized. Preserve selected-authority upgrade/restore and old-binary refusal barriers; migrated schedules remain disabled.

## Initial design audit checkpoint (implementation not started)

Three independent read-only lanes completed against `0336a90`. Their concrete
findings constrain the next implementation; no source file has yet changed.

- Prefer new authoritative `storage_*` resources. Existing `targets` and placement
  projection tables are in `authoritative_digest()`'s first-four-migration derived
  exclusion set; repurposing them alone would omit target intent from authority
  proofs. Keep legacy projection enabled/default semantics explicit. New storage
  tables naturally participate in whole-authority backup comparison.
- Normal `DatabaseAuthorityRuntime.open()` already rejects a stale selected schema
  marker before opening SQL; preserve that rule. Private maintenance lacks an
  upgrade phase. Add explicit root/service upgrade proposals and verified old-schema
  image inspection, preimage retention, qualified service migration and protected
  final publication. Root continues opening only private replicas. Extend migration
  qualification from crossing12 to every forward migration of owned state.
- `AuthorityImport._schema()` and `_ImageIndex` are current-chain-only even for
  historical inspection. Add a narrow supported-prefix inspection capability for
  immutable maintenance images, retaining current-schema-only mutation/startup.
  Ordinary restore keeps its current-schema candidate requirement or an explicitly
  documented upgrade procedure; no silent old-image restore.
- Controller stores original UUID but no root/export. A checked original adoption
  gets the root only from validated constructor/bootstrap authority. Keep a distinct
  unbound adopted anchor if source is unknown; never fabricate NfsBinding/Ready.
  TargetSnapshot remains fully bound scope. Old intent JSON/digests are unchanged;
  any migration-attributed sidecar must state the historical original scope honestly.
- New versioned resources should use `/api/v3/storage-targets` and `/api/v3/library`,
  preserving strict existing v2 shapes. Extend prefix projection and early admin
  mutation authorization, not handler checks alone. Reuse CONFIG_READ/WRITE,
  SQL offload, runtime writable/completeness and redaction handoff guards.
- Destination against immutable Library version commits atomically with Save.
  Legacy edits/export/admission that cannot represent nonoriginal placement refuse.
  Existing-key observation comes first and still returns queued original A after
  Save changes desired B. No silent reset to original or new default.
- A job-target sidecar must enter admission/seal/coalescing identity atomically,
  including exact spec/policy versions. Appending a snapshot after acknowledgement
  is invalid. Do not persist jobs.target_id=B next to literal-default schema1 intent.
  The task's required functional journey can queue A, Save B, rename/change default,
  replay A's key and reopen SQL while proving its exact scope unchanged. New B
  execution remains dependent on STG-004; any unsupported intake must refuse honestly.
- Native lifecycle guards cover accepted/uncertain work and provider operations,
  preserve retained copies and referenced identities, and prohibit cascaded deletion.
  Trusted health observations bind exact spec/policy version; no public Ready setter.

Read relevant actual schema/resources/admission and private maintenance contracts.
Before coding, settle the unbound-adoption/legacy admission compatibility seam and
job target seal/coalescing representation, then amend human contracts and any
actual ADRs in the same package. Allocate from the live index (currently172), not
from task IDs. Parallel coding needs isolated worktrees and exact ownership; none
has been assigned yet.

### Capacity preparation and bounded fixture archival

`.scratch/stg-002/capacity/` holds a prepared exact829-file manifest:13 known
NativePressure measured-bytes payloads and816 owned WAL0 read-index main files
from inactive `.scratch/s1h/p1`,1,604,362,240 bytes in29 batches. Maximum temporary
archive+full independent restore+metadata+reserve is203,423,744 bytes.168 unsuitable
candidates remain raw (43 selected/API,20 missing owner lock,104 missing/nonzero
WAL or SHM,1 unknown lock). No permission/label exception, SQL open/checkpoint,
archive/manifest/publication deletion, /tmp, NFS or production operation occurred.
All original locks/controls/sidecars/outcomes remain in place under the proposal.

Manifest SHA256 `b22d503db709f8eb247cc26b68d6faf12946907a46dbca9410bb66a6979fef08`;
compact script `c65611a2216f39ed1d8a128b7c23ce8046e1bd579371179769fb5516a054d3c4`;
common helper `5d046368f7c57ac8b202e07c3f651e43d48911dbf7e427497155dfd80ddd063c`.
Preparation made fresh before/after251-root/stdin-worker/outer-exit observations.
The original preparation remains retained without execution. Review found an
ancestor/output symlink custody gap, corrected in the separately preserved
`.scratch/stg-002/capacity-v2/` implementation. Root and an independent lane reviewed
the exact revised scripts before execution. V2 pins base/results/batch directories,
archive and restore descriptors; verifies gzip/PAX bytes and independently restored
hashes/metadata/xattrs; and rechecks retained control/lock identities and fresh
process absence before any original unlink. It opens no SQLite database.

V2 manifest SHA256
`0e0eb11657f737f2eb0fc45ff70567528cc52ee07ccafc6e123587b1ee8de1ea`;
compact script `cad0f3d452cd2c5963c5d0639e9c4e3bfac77ce2d678068ef3aae33aa1773b78`;
common helper `446df8f4f70a6b3bee477babf512b1a6249fab95fd2ecb41eaaa40006fdad96c`.
Executed serial indices0–28 with
`rtk proxy /home/tyler/Projects/hfcache/.venv/bin/python -I -S -B .scratch/stg-002/capacity-v2/compact.py --manifest-sha256 0e0eb11657f737f2eb0fc45ff70567528cc52ee07ccafc6e123587b1ee8de1ea --index N`.
All29 passed. Root rollup SHA256
`aa795cc27951ac8bc1c93dd3699519353c4e283b93aec6ecbb0b5a67b4f9fbbe`
records829 files/1,604,362,240 logical bytes, including43 inactive selected main
files, with original locks, sidecars, non-main controls and outcomes retained.
Original main-file paths/inodes/ctimes are historical, not runnable fixture claims.
Home free space subsequently measured about2.2GiB; it still needs renewed capacity
planning before the next long gate. No production, NFS or host-security change.

Post-action inspection mistakenly used ordinary reads on retained controls and
advanced2375 access times. Bytes, inode, uid/gid, mode, mtime and ctime remained
unchanged; no timestamp repair was attempted. The exact effect is recorded in
`post-root-inspection-metadata.json`, SHA256
`19451ba4f1edc240f31b9497a04e5ed4057107aad03c4a36e8dee6cf70f232d3`.
The per-action full-metadata proofs remain valid at each unlink. Future inspection
uses no-atime descriptors; later access-time effects are not hidden as unchanged.

### Integration checkpoint

Root integrated the isolated SQL/state and API/configuration patches for review;
no package acceptance is claimed. Schema13 preserves legacy tables and creates new
authoritative storage resources. State's24-case real-SQLite focused batch passed
79.33s; API policy/configuration and early authorization checks passed provisionally.
The exact job-scope14/core migration, integrated API journey, generated-wire audit,
human contracts, process upgrade/backup drills and package gate remain pending.
Generic database failure remains503; only the writer's proven native constraint
rollback can become409. An actual committed-but-unacknowledged write is not a
conflict. Initial root baseline batch was140pass/1fail (bounded Library export
row accounting); the correction passed the two exact-count regressions without
increasing limits. Preserve both failed and corrected evidence under `.scratch/stg-002/`.

### Integrated validation checkpoint (package still unaccepted)

Actual schema13 and14 are appended after the accepted chain; seed hooks run before
their checksum rows in each migration transaction. Original legacy table rows,
indices, SQL JSON/digests, sequences and archive bytes remain preserved. Native14
creates an immutable job-storage sidecar before sealing admission; retries copy
the parent's exact spec. Coalescing and read-set guards include that scope. All
operational capacity writers account for permanent sidecar bytes, including
cancellation, scheduling, worker bookkeeping and restore checks. Only a proven
native constraint rollback may become a storage409; a missing commit acknowledgement
remains503. Private upgrade proposals require strict integer format1.

The following are focused/provisional receipts, not a frozen integrated gate:

- `rtk proxy .venv/bin/pytest tests/unit/test_job_state.py tests/unit/test_storage_schema.py tests/unit/test_storage_state.py -q --basetemp=.scratch/s2root4`
  passed78 in106.20s, log `root-integrated1.log`.
- `rtk proxy .venv/bin/pytest tests/unit/test_storage_admission.py -q --basetemp=.scratch/s2root6`
  passed2 in2.60s, log `root-storage-admission2.log`. It proves a spec bind between
  capture/commit refuses without fragments, and a request fitting the old byte
  budget refuses when its new scope bytes are included. The first attempt retained
  a fixture-parent error (1pass/1fail); no product bypass or limit increase.
- The isolated API/policy batch passed24 in29.08s (`s2api-integrated3`), including
  actual TCP at root, `/management` and overlapping `/api/v3` public prefixes.
  It queued A, registered B, saved B, changed default/renamed A, replayed the same
  A key, closed/reopened the real SQLite owner and opened a second TCP server.
  A's scope/intent/job identity stayed unchanged and B stayed desired only.
  Fresh legacy B intake refused422/HFAPI006. It proves same-process SQL/API reopen,
  not an independent process restart or installed/NFS behavior. Earlier20pass/4fail
  and21pass/3fail diagnostic batches remain retained: missing scope timestamp,
  absent-policy status and incorrect test expectations were corrected explicitly.
- The isolated three-writer quota regressions passed59 in32.11s. The first native
  scope14 batch passed9 in41.51s, including10,000 valid retained native jobs under
  the unchanged10,001-row/8MiB snapshot budget with fewer than100 returned rows.
  A final mismatched-intent atomic rollback case is still being run.
- `rtk proxy .venv/bin/pytest tests/unit/test_wire_contracts.py -q --basetemp=.scratch/s2root8`
  passed41 in18.33s, log `root-wire2.log`. A prior combined model/wire diagnostic
  retained347pass/5fail: four strict-format cases awaiting the integrated strict
  proposal patch and a new-route inventory assertion now corrected.
- The documentation checker passed230 human pages/35 helpers; nine Root storage,
  Library, admission and quota source modules passed explicit types after a tuple
  annotation fix. These checks do not replace final integrated validation.

The public IR now contains296 precise definitions. Root reviewed the changed
server-config and API startup/boundary source pins: only opt-in SQL resources and
their early authorization were added to that context, with unchanged bootstrap
payload/capabilities. The existing browser semantic context hash was updated after
that review. Generation now recognizes the explicit v3 namespace and the reviewed
ASCII TargetId regex with true end-of-input handling. Independent original-model
corpus coverage is being extended before wire acceptance; generated files were
produced through the official Python/TypeScript tools. Failed generation attempts
(stale audited sources/context, closed namespace and unknown regex) remain recorded.

### Further bounded capacity evidence

`.scratch/stg-002/capacity-g16/` remains unexecuted. Independent review caught a
missing exact action root in its fresh process proof; retained251 roots did not
cover g16. The revised `capacity-g16-v2` preserves all those roots and explicitly
adds the exact owned old scope, for252 fresh roots. An otherwise unclassified
protected SSH cwd denial stopped initial preparation; its exact existing session
UID/start/command-hash/cgroup was classified and pinned, with no generic exception.

After Root and independent review, serial indices0–16 all passed with full archive
CRC and independent metadata/content restore before unlink. The exact manifest is
`d71c5a2b4043512ca6b4635e6ee322f650c81693d06a90444a4113c006d41d54`;
common helper `16c50c3ebcd14c65bea4ac44fbbfeaf315c939379cd95a6aadea6e43f2dfd6c6`;
compact script `2d5478e362b440ebddadf411a7996cec6bf3b98f129592b62390dbfe32b2a757`.
Command:
`rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/capacity-g16-v2/compact.py --manifest-sha256 d71c5a2b4043512ca6b4635e6ee322f650c81693d06a90444a4113c006d41d54 --index N`.
Root rollup SHA256 `274d039f330a13d9532de83e64847eba647f067f8f835d89a1de62da61892aa6`
records811 files/875,712,512 logical bytes (2 known measured payloads and809 WAL0
main files). All original locks, sidecars, non-main controls, outcomes and archive
artifacts remain raw. Original main paths/inodes/ctimes are historical; complete
bytes/metadata remain in verified PAX/gzip. Post-action Root inspection read only
new result JSON, avoiding the earlier access-time mistake. Home still measured
about1.6GiB free after ongoing new fixtures; another long gate remains deferred
pending enough measured capacity. Additional known-old-fixture proposals are
preparation only until separately reviewed; no NFS/production or security change.

### Final focused validation and gate preparation

This checkpoint supersedes earlier pending-work descriptions; the package remains
unaccepted. Final deltas are integrated on Main above `0336a90`. Adoption refuses
extra legacy targets or unmapped target-bearing evidence transactionally, without
changing old rows, SQL, sequences or the published migration13 SQL checksum.
Ordinary original-target unselected catalog generations remain supported history.

- `rtk proxy .venv/bin/pytest tests/unit/test_storage_schema.py tests/unit/test_storage_state.py tests/unit/test_storage_job_scope.py tests/unit/test_storage_admission.py tests/unit/test_storage_database_restore.py -q --basetemp=.scratch/s2rootc`
  passed55 in235.16s against final integrated storage code. Actual child exit0
  was observed and joined; log `.scratch/stg-002/root-storage-final1.log`.
- The isolated authority seven-module suite passed195 in368.09s, including real
  schema12→14 and4→14 upgrades, queued native history, process/freeze/interruption
  boundaries and unchanged quota limits. Exact commands/source identities and
  failed attempts: `authority-validation-receipt.json`, SHA256
  `61fc70edb2a6abb7f3a817053360f71e85d53c7ae4ebca2f6d4a8395c4425c0a`.
- The actual installed predecessor wheel refused schema14 before SQLite connect,
  listener bind or archive read.203 installed files matched the retained wheel;
  all142 loaded application modules came from its installed site. Log:
  `authority-installed-predecessor2.log`; first harness failure retained.
- Four target-aware restore cases passed: exact preservation of all12 storage
  authority tables/scope, and global recovery hold when a newer target,
  destination or version is missing. Receipt `storage-restore-validation-final.json`,
  SHA256 `f2e8923876237fb8b01f304c9953b172d04e84cd2e1d2d41281a5b0a305a2d8e`.
  Initial policy-comparison fixture mismatch and corrected runs are retained;
  the integrated55-case run includes the final fixture.
- Final native14 coverage passed12 in50.15s, including10,000 retained native jobs
  under unchanged10,001-row/8MiB limits with fewer than100 returned rows.
- A real-TCP audit found malformed route IDs and framework-matched final line-feed
  aliases could wait for bodies before administrator authorization. Authentication
  now covers the matched route grammar before reception; strict path validation
  then rejects invalid authorized paths before reception. Seven updated regression
  case bodies passed via a bounded driver with one real authority and fresh TCP
  lifetimes at three prefixes. This is driver evidence, not seven independent
  parametrized fixtures; ordinary execution remains required in the gate. Receipt:
  `storage-target-boundary-final-review.json`, SHA256
  `e071147a54b5925ddeca04c1d95af3d1e6ce600f9b3a7d32a8eb7811bcfdc33a`.
  Original probes, instrumentation failures and intermediate fixes remain retained.

Official wire generation includes296 definitions/124 routes; the independent
corpus has977 accepted/2000 negative cases. Final source digest:
`a652f832b701ce1a819a01d8829b497278da540d06d5ad43aa7308914e3264dd`.
No generated-file edit substitutes for the original-model oracle. An authentic
`ca22614c4f33e356ec1062e0022aca3266c35174` source/model comparison confirms raw-TOML
configuration hashing and historical cutover custody remain compatible, rather
than hashing newly added model defaults. Receipt:
`predecessor-config-compatibility-review.json`, SHA256
`03db86acfada5e9713aac32779d338546aa197f4e724d4303af15f0c784faf99`.

Human-page dispositions: update `api.md` (v3 resources/grants), `configuration.md`
(restart-only profile/protected policy), `schemas.md` (authority13/14/upgrade),
`database-authority.md` (private upgrade), `storage-targets.md` (available resource
workflow and honest unavailable capabilities), `web-ui/library.md` (one identity,
desired versus actual placements, synthetic A/B example), `architecture.md` and
`invariants.md` (authority/admission/exclusion seams). Amend ADR168/171 and index;
create ADR173/174 for storage authority and qualified upgrades. Retain `jobs.md`,
`cli.md`, `consumers.md`, `database-operations.md` and `recovery.md`: their original
commands, consumer verification and stopped-owner recovery guarantees remain valid;
new target details link through changed contracts. No page removed/consolidated.
Alignment passed230 human pages/35 helpers; policy/request JSON and server TOML
examples were checked. The frozen-source gate repeats applicable checks.

Ten owned-fixture archival sets completed serially with independent review, fresh
process proof, original locks/sidecars/controls retained, gzip/PAX CRC and full
independent bytes/metadata/xattr restoration before each original main unlink.
Summary `capacity-final-pre-gate.json`, SHA256
`a97d481f48ac575a650a124c97a173fc7adbda7041c5aac32288234d2414c800`.
The first unbounded large-UI preparation was never executed below its capacity
requirement. A separately reviewed96MiB hard compressed-sink variant passed13
self-tests then both UI3 batches; full restore/custody checks were preserved.
Later UI4/UI5 and one exact UI6 prefixed main used conservative original guards.
Measured Home5,752,717,312 bytes and Root505,573,376 bytes satisfy unchanged
5GiB/384MiB gate floors. Original main paths/inodes/ctimes are historical, with
complete bytes/metadata retained. No SQL open, NFS, production or security effect.
The earlier control access-time disclosure remains valid; no timestamp repair.

The strict command is `rtk proxy scripts/check.sh --require-web --with-build`.
External harness `.scratch/stg-002/gate1/revision2/` preserves it, adapting only
two pytest basetemps to exclusive owned roots and retaining exact forwarded argv.
HOME/CODEX_HOME and existing caches remain unchanged. A single owned TMPDIR and
already provisioned web tools are explicit. The final new source manifest
`source-reviewed1.json` SHA256
`dbdbeb383a9847c75f33419fa1e9489221a4c16cdc0b2e5aabd77c0e7e283bb5`
binds1270 relevant paths above `0336a90` to identity
`6e027a8346c9fb68e29a50e558cb09490473665f238a980099cb5ee23c56ae62`;
agent execution records remain separately mutable. Command success requires fresh
independent source and complete process/fixture closure before task acceptance or
local commit. Both authorized NFS exports remain untouched and unproved; actual
provider and failure acceptance remains required in later eligible packages.

Gate1 subsequently reported backend failures in `test_database_policy.py`,
`test_database_restore.py`, `test_database_restore_boundaries.py` and
`test_docs_config_contract.py`. The original run remains live and unchanged while
collecting any further failures. Two isolated baseline reproductions failed as
expected in6.19s (receipt `gate-regressions-baseline1.json`), then passed in6.57s
after minimal test-only corrections (receipt `gate-regressions-corrected2.json`).
The policy race spy must follow the intentional internal authority-projection
method; historical native12 fixtures must pin the restore module's migration
reference along with the other three modules. Historical12 expectations and the
production current-schema guard remain unchanged. Subprocess-helper correction
requires its own targeted runtime proof before integration. A separate minimal
`docs/server.md` candidate adds the missing `storage_targets` top-level row; its
17-field coverage/default/link validation passed. No Main source correction has
yet been applied: frozen gate1 identity and all failed evidence remain preserved.
After actual gate1 exit and fresh stopped-process/fixture proof, integrate reviewed
corrections and run a new complete strict gate against a new retained source pin.

Gate1 is now terminal: actual tool session50311 returned exit1, matching its child.
Full log SHA256 `2865ce9b000c43eb15296b88770ddead4fc60d306c55e3219cbf8a7be72292cb`;
outer-exit receipt `gate1/post-review/outer-exit.json`, SHA256
`c8ca2145cb6fab97e3c212158aea6237500c2d2a70f5c90445b2f06bcd4dfab8`.
Source identity remained `6e027a8346c9fb68…` and monitor errors were empty.
The new storage admission/restore/scope/policy/schema/state/API modules all passed
within this run, but28 compatibility/security-inventory/documentation failures
prevent package acceptance. The strict web, wheel and installation stages were
never reached. All failures remain retained, rather than combined with focused
passes into a synthetic successful gate.

Further isolated corrections preserve native schema8→9 claims, complete native14
schedule charges at exact0/−1 headroom,296 original wire definitions and a current
schema14 recovery server. Focused outcomes: extra3 baseline failures then4passes;
real Basic admission and the API/CLI retry/cancel/schedule journey passed, with5
worker cohorts joined normally. Receipts: `gate-regressions-extra-final-review.json`
and `job-recovery-regression/validation-final.json`. The independent REST inventory
candidate now names all12 new v3 methods and explicit grants/closed bodies; its
runtime remains held until the failed-run stopped proof completes. A separate
three-change TypeScript oracle candidate updates the reviewed definition count,
target path input and placement cursor input. No Main correction is applied yet.

Failed stopped observations are also retained: `verification1.json` rejected an
unchanged root-owned baseline directory because the inventory check was too broad;
the corrected observer keeps baseline entries metadata-only and requires ownership
for its exact107 added fixture roots. `verification2.json` then encountered a
preexisting zombie's unreadable descriptor directory. Its stateZ, empty command
line/mappings and absent cwd were observed; explicit stable zombie classification
is being prepared without ignoring live/uncertain owners or changing host security.
Neither failed observation establishes fixture closure or a passing gate.

All nine further large-file archival proposals remain preparation only: three
remaining old UI mains plus six explicitly synthetic benchmark mains, within the
unchanged704MiB/one-row conservative batch bound. Independent review receipts are
`capacity-dbr-remaining-ui-independent-review-v1.json` and
`capacity-dbr-benchmark-six-independent-review-v1.json`. G14 had zero eligible
files and remains no-action with concrete diagnostics; its guards were preserved.
Observed backend footprint plus the existing two715MB built-UI fixtures informs
a stronger Root prelaunch budget of at least7GiB measured Home free space for
gate2, while the harness's5GiB minimum and Root384MiB floor remain unchanged.
No logical-byte total is claimed as a physical free-space gain. Archival actions
still require fresh failed-run closure, exact review, original locks and serial
capacity/restore/CRC proofs; no NFS or production operation has occurred.

The final failed-run observation passed as `STOPPED_GATE_FAILED`, without granting
gate acceptance: `gate1/post-review/verification3.json` SHA256
`c960f76e4112955e948e683753b93be0db3a7cee25f6a0219317658e814360ff`.
It checks360 scopes and exact cohort PID/start absence; the unrelated historical
zombie requires two identical full-identity observations, stateZ, one thread/task,
empty mappings/command and absent cwd. Actual cohort zombies cannot substitute for
joined absence. Root retained both earlier failed observations and precise fixes.
The expanded security module's first run was48pass/2fail because its old schedule
section parser consumed the newly appended level2 heading. A narrow section-boundary
correction retained all exact inventories and assertions; fresh second run passed
all50 cases in20.44s. Both fixture roots, logs and source identities remain retained.
After both joins, fresh `final-preintegration-stop.json` SHA256
`dc13d26e025cd5a245e162151f76cd7da5728c58efd1f4a8be7579875ea63f17`
checks362 scopes and unchanged source before integration.

Root then integrated the six reviewed corrective patches: eight Python test/fixture
files, one TypeScript oracle and the missing `server.md` settings row. Production
module bytes and the wire digest are unchanged. The TypeScript oracle retains all
serializer/negative/route/result assertions while updating296 definitions, an
explicit target path value and the placement cursor. `server.md` disposition is
**update** for its complete top-level configuration index; other human dispositions
above remain valid. Exact patch/source/runtime receipts remain under `.scratch/stg-002/`.

Nine reviewed old UI/benchmark main files were archived serially, with all nine
actual child exits0 and full restore/CRC/custody proofs. The unchanged original
locks, sidecars, controls, credentials, manifests, publications and outcomes remain
raw; old main paths/inodes/ctimes are historical. The final rollup is
`remaining-capacity-final-rollup1.json` SHA256
`03d6a994f3a5d83b63c1b75d87a200fd05487cb225e24da5d5ee6eea9a0752a2`.
It records6,499,061,760 logical bytes preserved and independently measured
Home7,997,046,784 bytes available after actual joins. Review-normalizer failed
attempts were retained; they performed no archival action. No guard or bound was
reduced, and no logical-byte total substitutes for a measured free-space result.

Post-integration checks passed: eight Python files' Ruff/format; full Pyrefly
0errors(30suppressed/80warnings); documentation230pages/35helpers; official Python
contract export; and `rtk pnpm --dir web run check:wire`, `lint`, `typecheck`,
`test:unit`. The last ran61 files/4,665 tests with no skipped cases in37.62s;
logs are `post-corrections-web-{wire,lint,types,unit}1.log`. These focused results
do not replace the complete gate.

Gate2 is now running the unchanged
`rtk proxy scripts/check.sh --require-web --with-build` through reviewed external
`gate2/revision2/`, harness SHA256
`e2da3c4eb68c2a7edc2f3bd2622e64dfc132b30643a7cc462ba5d929f49496ea`.
New source manifest `source-reviewed1.json` SHA256
`937b5400ba1776f73c55cc5e2405860c80ed499b4c2dbce3dcd5a6e31fc6f322`
binds1,270 relevant paths above `0336a90` to source identity
`095efcd7e9b7332f163e2a0b9b529438a5811e52c2d063211fd2d423ccbc7441`.
Root review SHA256 `8d132b633e4ef3c47c09c7b841bab774796cc813ac1e710e0947875934ada550`
checks13 tool pins, exact script substitutions and measured Home7,996,719,104
bytes/Root503,017,472 bytes. Inherited HOME/CODEX_HOME/caches remain unchanged;
only two fresh pytest basetemps and the existing explicit tool/TMPDIR overrides
apply. Actual tool session77341 is live; early stages passed and13,978 selected
backend tests started. Final source/process/fixture verification remains mandatory.

### Gate2 terminal result and next validation, 2026-11-15

The actual second strict command joined as tool session77341, exit1 (terminal
chunk459632). Backend pytest completed in3,368.05s with2failed/13,976passed/
52deselected. Both failures are
`test_mcp_acceptance.py::test_every_rest_role_and_real_command_remains_identical_with_optional_mcp`
(`rest-alone` and `rest-and-mcp`): the shared REST inventory includes the new
storage methods, while this test's outcome helper still classifies only the older
grant groups. The new admin-only storage profile correctly returns403. Production
grants are unchanged; the candidate adds explicit storage-route expectations and
retains real command, archive, credential and fourteen-tool trust assertions.
All other backend cases passed. Later web/build stages were not reached.

`gate2/revision2/result.json` SHA256
`bea00fc10ef17576593a1ac2cc86008f27ed382b2f9a93e879dcd9709b7aff6c`
retains the actual return and log SHA256
`7b71c7c652ad5906b941a725a9529165603326d94696d8ccd52ee2c37a2e59ca`.
`post-child.json` records unchanged frozen source and no monitor errors. Root
recorded the actual join in `gate2/post-review/outer-exit.json`, then ran:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/gate2/post-review/verify_post_gate.py --mode stopped --verifier-sha256 79d49bcda168c85959441c634f2cd9f485d356377ff4f14ac97021f166e01385 --output /home/tyler/Projects/hfcache/.scratch/stg-002/gate2/post-review/verification1.json
```

The observer joined0 and returned `STOPPED_GATE_FAILED`, `gate_acceptance=false`;
receipt SHA256
`8611dc8cf86450ca2c86eb5ec0a8d3507a64ba7f32d7bf26c3eaa8fdc7cd9127`.
It freshly verifies source, exact process identities and all retained fixture
scopes before any new runtime. This proves failed-run closure, not acceptance.

Minimal isolated test patch `mcp-acceptance-v3-1.patch` SHA256
`99881469c0f7171d804dda5a083f2f74887b98af04b98034bca14b37a19432d9`
changes only imports and the REST outcome helper. Ruff/format and an AST comparison
passed; its whole-module runtime is now authorized at a fresh owned `s2mcp1`
fixture root with a64MiB forecast. Main source remains frozen until that actual
join and review. Home has about4.21GB available; prepare and review bounded,
lossless archival of explained stopped test fixtures before another full gate,
retaining all failed evidence and the7GiB prelaunch budget. Neither test share
has been touched. STG-003 is not active.

The isolated whole MCP module subsequently passed5 cases in8.72s; actual tool
session46086 joined0. Exact command:

```sh
rtk proxy env PYTHONPATH=/home/tyler/Projects/hfcache/.scratch/stg-002/worktrees/gate-regressions /home/tyler/Projects/hfcache/.venv/bin/python -m pytest tests/unit/test_mcp_acceptance.py -q --basetemp=/home/tyler/Projects/hfcache/.scratch/s2mcp1
```

The working directory was the isolated `gate-regressions` worktree. Final receipt
`mcp-acceptance-v3-1-final2.json` SHA256
`3b1a9bc999f61d4191b31a6e11408cf67a39f4f4995bc2c3b6b9496319c35ef0`
records all1,270 isolated source inputs unchanged, all four observed process
identities absent after the actual join, no current scoped process and368,640
allocated fixture bytes. This is local in-process ASGI and synthetic archive
evidence, not TCP/SQLite migration/provider/NFS qualification. Main remains
unchanged until capacity preparation/review and any approved serial actions close.

Root confirmed the new capacity guard does not compare live Main against historical
source095; it pins the historical receipt and runs only fresh stopped-process
definitions. Root therefore integrated the reviewed MCP patch without waiting for
unrelated fixture archival. A source comparison proves exactly two relevant changed
paths since gate2: that test helper and `web/test/database-api/README.md`. The README
disposition is **update**: say “current selected database authority” instead of the
obsolete schema12 label, preserving its real source-fixture workflow and limitations.
There is no production code, wire or behavior change. Ruff/format/diff checks pass;
documentation alignment again passed230 human documents/35 helpers.

The final gate3 source was captured with:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/gate3/revision2/pin_source.py --name source-reviewed1
```

Its1,270 relevant paths bind manifest SHA256
`12d30d4ccba8ac3ed00ca8adf50506db527b7f07efd0ebc9d9489277faae294e`
to source identity
`c538acff4a34272edbcb21003dcc8e03374aaef3c47ab627aa9266a6c0583144`.
`source-root-review1.json` SHA256
`19c9e85427bace97e8c49d203584d9b069fcc0299d1cd6f462ed5d8a2ae5e0c8`
records the exact two-file delta and focused evidence. Gate3's four scripts are
byte-identical to gate2 after only base/fresh-runtime substitutions; its13 actual
tool pins match. Harness SHA256
`27e85f75e1431377c242fb434b4e5ec5dd3aa7d86beb55725b85b69a5e2812b1`.
The initial Root comparison failed because its normalizer considered only absolute
base paths; correcting the comparison to include the reviewed relative base passed
without modifying any script. Both attempts are recorded in `root-static-review1.json`.
No new gate or runtime was launched: actual Home>=7GiB and final capacity/action
closure review remain prerequisites. Relevant source is now frozen atc538acff.

### Reviewed fixture capacity recovery and gate3 launch

The two new primary archival proposals cover only the stopped gate1/gate2 owned
fixture roots `s2g/p1` and `s2h/p1`. They retain the conservative63MiB/batch,
48-row and2GiB/scope limits; all lock/WAL0/SHM/default-attribute/ancestry/noatime
and full independent restore/CRC checks remain. Their30+30 batches contain
1,706 explained files:26 known-format NativePressure payloads and1,680 inactive
database mains. All original non-main controls, sidecars, locks, credentials,
outcomes, archive payloads/manifests/sentinels and publication identities remain
raw. Archived main/payload bytes and metadata are preserved in verified PAX/gzip;
their old paths/inodes/ctimes are historical.

Prepared aggregate `capacity-closed-gates-prepared-v1.json` SHA256
`a4c2a7647644f93311f4594e848d4fece83a93f159f7f8a0d6d9a7c23ae862a5`
binds gate1 manifest `f358a10014c66b96aae2743f66c16b33072498f913f2e5f6716b4e9121e31d4a`
and gate2 manifest `cb2b5291bc50b0eab79e798f614b2b9a1805b4401eec059279f86b676990e9fe`.
Independent current-custody review actually joined0 and checked all1,706 originals
and5,066 unique controls/locks using O_NOATIME/full hashes/native patterns and
metadata/lineage/default attributes; receipt SHA256
`0c5056a7c67f487cf92843951480a2313679ba3d0bae035abf51b1ab2a4be0d0`.
One parallel read-only preparation correctly held when the broad process guard
saw the other capture's active fixture descriptor. That failed gate2-v3 attempt
is retained; subsequent gate2-v4 capture was serial. No archival action occurred
before review and actual preparer/reviewer joins.

Root reviewed the action-preserving diffs and the serial orchestrator; an
independent static orchestrator review found no blocker. Exact approved command:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/run-closed-gate-capacity-v1.py --review-sha256 f1bfae076183949e40ba01e030bf240b045bc939e81ad0227e5e00d080910bb5
```

Actual tool session81408 joined0. All60 batches passed complete restore/CRC and
actual child joins with no observed survivors or monitor errors; exact individual
commands, source pins, intents, logs and results are in `closed-capacity-actions1/`.
Fresh rollup SHA256
`f6fe98dc3f106b85521774ce603650cdc23881a4e5ac8988a0db28666fb8a544`
rechecks424 observed process identities and all archive digests. It records
3,445,837,824 logical bytes preserved and measured Home7,392,632,832 bytes,
truthfully below the7GiB launch prerequisite.

Root therefore used a separately reviewed, conditional, exact one-file backup
plan for the previously excluded855,265,280-byte synthetic controlled1 benchmark
main. This new plan explicitly uses896MiB/one row/2GiB total, constrained to that
exact path/size/full hash; all earlier704MiB plans and all security/custody/restore
guards are unchanged. Conservative full restore cost is1,781,833,728 bytes.
The first prepared backup had a writer/checker qualification-label mismatch;
Root caught it statically before any action. V1 remains intact; fresh v2 corrects
the label, with unchanged archive/restore action. Independent v2 current review
actually joined0, receipt SHA256
`0266295b97e202c90e28c60993565c3ced3ef66b3aaf65b6b84b294aa3e47367`.
Exact action after the60-batch join and fresh checks:

```sh
rtk proxy .venv/bin/python -I -S -B /home/tyler/Projects/hfcache/.scratch/stg-002/capacity-dbr-bench-controlled1-896-v2/compact.py --manifest-sha256 20da3a0f10394856e8fe50d11ac589694419671c87a5b14e1e8929029125e0aa --index 0
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/verify-capacity-before-gate3-v1.py
```

The backup actual session36122 joined0, PASS result SHA256
`379334a7685193313db202f0924c96ac3375a3e8d03013227748fd3107b2b3b5`.
Final verifier session12775 joined0, receipt `capacity-before-gate3-final1.json`
SHA256 `832a811d816fce0f1380f52f8ec8faf30768229832a3f5690fcc62fd0bd029ae`.
It checks all426 new capacity identities absent plus1,781 prior/current/MCP
identities,471 complete old/new fixture and action scopes, fresh argv/cwd/FD/maps/
stdin-worker checks, exact protected/historical-zombie constraints, finalc538
source/harness and all13 tools. Total4,301,103,104 logical bytes are preserved;
actual measured Home8,188,715,008 bytes and Root503,009,280 bytes pass the budget.
No logical-byte total is used as proof of physical gain. No SQL/application,
NFS/provider, mount/security or production operation occurred.

Root final gate3 review SHA256
`e7cbbb36f35fff07ac73905e74549254afc103d2c74910600a391cda155061bb`
remeasured Home8,188,534,784 bytes and launched:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/gate3/revision2/launch.py --source-manifest source-reviewed1.json --source-sha256 12d30d4ccba8ac3ed00ca8adf50506db527b7f07efd0ebc9d9489277faae294e --harness-sha256 27e85f75e1431377c242fb434b4e5ec5dd3aa7d86beb55725b85b69a5e2812b1
```

Actual tool session3443 is live. Its unchanged child command is
`rtk proxy scripts/check.sh --require-web --with-build`, on sourcec538acff.
The live canonical outer pin `outer-wrapper-live-pin2.json` SHA256
`1b4c6dda7eecc685f7f5dc3df295316bb74fd24380f015e5ce66c9351e3e8daf`
binds outer3803312/start92987170, launcher3803313/start92987172 and child
3803344/start92987355. The preceding full nested live observation is also retained
unchanged; the companion supplies the established flat observer fields. Early
lock/sync/export/format/lint/types/docs stages passed and backend pytest started.
No full-gate outcome or acceptance is claimed until actual termination and fresh
independent source/process/fixture closure. Both NFS shares remain untouched.

The gate3 post-gate observer is prepared and independently reviewed, not run.
Script `gate3/post-review/verify_post_gate.py` SHA256
`1d2f3386d8b6b83883f40ac3f1cc7d551dc5bd48ab6997af83b431a0f94818d1`
binds actual launch/tool3443, sourcec538, all471 inherited capacity scopes and all
426 capacity identities. It reconstructs the1,781 earlier gate/MCP identities
from their actual pinned records instead of treating a saved count/digest as a
fresh absence check. All2,207 old identities precede ambient exceptions, with
every new actual gate/descendant/uv/browser identity additionally required.
Independent static review receipt SHA256
`df9560570cfc973e94240df4b5195a235266e30ae523f391ac55a55b75ead314`
found no binding/coverage defect. Root read the full delta and confirmed every
function except the three deliberate binding/scope coordinators is AST-identical;
the new capacity-input function retains exact source/actual-join provenance.
Normal producer closures, full stages,13 tools, exact two pytest adaptations,
environment preservation and role-appropriate read-only fallback limits remain.
Static preparation grants no acceptance. After the actual tool3443 terminal join,
Root must create the actual `outer-exit.json` receipt and invoke the reviewed
observer against final artifacts; an observation timeout is not a stopped process.

During the live gate3 backend run, pytest reported one `E` in
`test_database_job_process.py` at26% progress. The gate is still running; the full
traceback and terminal summary are not available yet. Preserve this run and its
frozen source, inspect the relevant process-fixture source read-only, and wait for
the actual result before diagnosis or isolated reproduction. No mid-run source
change, restart, timeout extension or acceptance waiver is authorized by this
observation. The final task audit remains pending.

Independent completion mapping was refreshed againstc538 as
`stg002-completion-audit-prep-v2.json` SHA256
`e6390927c486407ca74d02d96966f92f9baaefae34198a8bfe0dbfc42ff3906b`.
It verifies49 source/doc/test pins and13 receipt hashes, preserves v1 and maps all
five requirements/four criteria plus current human-page dispositions. It finds no
concrete source omission and explicitly retains the pending complete gate and
post-join observer. Static coverage and the61 fixture archival successes are not
gate/provider/NFS acceptance; the newly observed runtime error still requires a
concrete diagnosis and successful required validation.

At60% of the same live gate, `test_mcp_acceptance.py` passed all five cases,
confirming the earlier MCP expectation correction inside the integrated run.
The database-process progress line contains19 pass dots and one `E`; its exact
setup/teardown phase remains unknown until the terminal traceback. A read-only
source map identifies immediate readiness JSON parsing and non-atomic readiness
publication, plus worker/controller join and closure checks, as concrete possible
exception sites. It does not establish that any one occurred. No timeout or
termination assumption, source change or reproduction has been made mid-run.

### Gate3 terminal error and confirmed fixture diagnosis

Actual session3443 joined exit1 (terminal tool chunk1cf75a). The complete backend
result is13,977passed/52deselected/1error in3,355.96s; web/build stages were not
reached. The sole error is setup of
`test_actual_report_commit_death_preserves_pending_frame_and_original_worker[checkpoint-prepared-before-/management]`.
The traceback reaches `start_controller`→`wait_for`→`ready` and fails
`json.loads(self.ready.read_text())` with `s=''`. The controller fixture publishes
that file with `write_text`, exposing an empty existing file before its complete
JSON is written. This confirms the readiness publication race identified by the
source map. There is no chained cleanup error in this traceback; no timeout or
production-storage failure is inferred.

Result JSON SHA256
`4dff35bf999552ba759cab976cd691b37bec0dedc2a24b71d52a1aaa17f4734a`
binds full log SHA256
`28bbaa7bc76ba12b08a639ee4e9ee68e29935b8b216d020377846a171913d1eb`.
`post-child.json` SHA256
`74bfbd4ee11b4e5ff0c89c448c840f0cd8cfa1e9776a9c320822df9f84ef883c`
records unchanged source and no monitor errors. Root's actual outer-exit receipt
SHA256 `559c8a9edbab31eba784d5ffd8ab5e4cd34c931b3f2b3f0c56b9be06b97a7375`
was written only after the actual tool join. Root then ran:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/gate3/post-review/verify_post_gate.py --mode stopped --verifier-sha256 1d2f3386d8b6b83883f40ac3f1cc7d551dc5bd48ab6997af83b431a0f94818d1 --output /home/tyler/Projects/hfcache/.scratch/stg-002/gate3/post-review/verification1.json
```

Actual observer session53718 joined0, `STOPPED_GATE_FAILED`, `gate_acceptance=false`,
receipt SHA256
`67204f70916afcb1b49a00c4c935f62c76d997a7cf376c0c5d310fc5f563e6cc`.
This freshly proves failed-run closure, not acceptance. Only after that proof may
the next isolated runtime begin. The minimal correction will publish complete
readiness JSON atomically in the producer, preserving payloads, reader failures,
timeouts, process/drain/outcome assertions and production code. Static review and
the full existing20-case process module precede Main integration and another
complete strict gate. No retry loop will hide malformed readiness.

Current Home after the failed run is about4.39GB; another long gate still requires
the7GiB prelaunch budget. Metadata-only remaining-family inventory found no large
WAL0 candidates in the339 previously skipped paths; their entire main/WAL/SHM
allocation is only300.5MB. No new family/WAL protocol was proposed or executed.
A bounded partial old-gate allocation histogram points to maintenance images but
does not establish source provenance or cleanup authority. All metadata failures,
limits, reports and absent completeness claims are preserved under `.scratch/stg-002/`.
Any additional archival still requires exact owned-source attribution, full
lossless custody/restore checks and fresh stopped-cohort review. Both NFS shares
remain untouched; STG-003 is not active.

Atomic readiness candidate `database-job-readiness-atomic-v1.patch` SHA256
`7c4af340d9230ed03c09a76f0fff7d1d4ae13243cd6fa5e565705bc7a6b713c4`
changes only the isolated process fixture producer. It creates an exclusive,
nofollow0600 sibling pending file, writes identical JSON, closes it fully and
atomically replaces `ready.json`. The reader remains fail-fast; no timeout,
payload, Harness or test assertion changes. Static AST comparison, Ruff/format
and Pyrefly passed; initial formatting failures remain retained. Root review
SHA256 `8e1b950f104759166f940541ece060f0f4a48b601cd50ac3fbc215cfcdfee07d`
authorizes only the existing whole20-case process module before Main integration.

Actual focused outer session58937 is now running at fresh `s2ready1`, with a64MiB
fixture forecast and exact locked Main Python/isolated worktree source. Input
manifest SHA256 `96f09cb656c90b703d7b9c2a3852fb3b73287f270e78f589262224889594cc98`
pins all1,270 worktree inputs. Apart from the candidate, the worktree differs from
c538 only in the two explicitly retained historical documentation files
`docs/server.md` and `web/test/database-api/README.md`; every runtime dependency,
production module and other test matches. An overstrict initial two-path check
stopped before any runtime and is retained; neither documentation file enters
this patch. Actual command, working directory and before/after source/process
evidence are retained by `database-job-readiness-atomic-v1-run.py` SHA256
`69b9d433840865d8e1b61025e3a9af4c2e6ce40736dbfd84e05087b5f491ba75`.
No focused result or Main correction is claimed until actual join and fresh
process/fixture closure.

Gate4 harness is prepared only at `gate4/revision2/`, SHA256
`cc9043e84460f6322716e89986fcadd3d27f284c989610c775bb25270edcd2f8`.
All four scripts preserve gate3 behavior after only base/fresh-runtime path
substitution; all13 actual tools match. Planned `s2j`/`.s2tmp4` and reservation
names remain absent. No final source capture, test or launch occurred. The first
static check used system Python3.12 and rejected existing3.14 syntax; the correct
locked3.14 check passed unchanged scripts, with both attempts retained. Final
source/capacity review and the7GiB/384MiB floors remain mandatory.

The focused module subsequently passed all20 cases in151.77s. Actual outer58937
joined0 (terminal7f0d64), with all1,270 inputs unchanged. Exact command, from the
isolated worktree:

```sh
rtk proxy env PYTHONPATH=/home/tyler/Projects/hfcache/.scratch/stg-002/worktrees/gate-regressions/src:/home/tyler/Projects/hfcache/.scratch/stg-002/worktrees/gate-regressions /home/tyler/Projects/hfcache/.venv/bin/python -m pytest tests/unit/test_database_job_process.py -q --basetemp=/home/tyler/Projects/hfcache/.scratch/s2ready1
```

Final receipt `database-job-readiness-atomic-v1-final.json` SHA256
`195f9e571499018195767ddf902cdf15e247979769907252f7b66e7fb57a7d14`
records all72 original process identities absent,574 inherited/new scopes freshly
checked for argv/cwd/FD/maps/stdin matches and no signals or cleanup. Intentional
fault crashes are distinguished from normal producer/drain assertions. Peak
29,138,944 allocated bytes is within the64MiB forecast; all fixtures remain.

Root reviewed that receipt, applied only the owned patch and proved exactly one
relevant path differs from gate3c538: `test_database_job_process.py`, candidate
SHA256 `b0b9a7800c8d7b4c19ddbd2da4df792069c847e2db55a030cfd212b3e7c87328`.
Production code, wire/config/schema and every other relevant path are unchanged.
Ruff/format/diff checks pass and documentation alignment again passed230 pages/
35 helpers. Root captured the final gate4 source with:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/gate4/revision2/pin_source.py --name source-reviewed1
```

Manifest SHA256 `eea3aaf354d32f7d3d521d1a0e95df035d5a26b693c61e7ac39445b562cac8f7`
binds1,270 relevant paths to source identity
`d34d94164ff50f333488b4707eb44b752e03367a7a7667db4ec2ce852e3074b5`.
Relevant source is now frozen. Gate4 has not launched; reviewed source-fixture
capacity recovery and final fresh closure/tool/budget review remain prerequisites.
The successful focused module is not a replacement for the required whole gate.

### Gate4 capacity checkpoint

The standard closed gate3 archival plan completed after Root and independent
review. Manifest SHA256
`247f3aa894267e97edb8f75deabcd0f38ed8433fe84eac4cd1df7a2a51835bce`
covers856 owned files (13 NativePressure payloads/843 inactive WAL0 mains),
1,726,681,088 logical bytes in30 batches. Existing63MiB/48-row/2GiB limits and
full restore/CRC/custody logic are unchanged. New read-only current-stop helper
SHA256 `e549e1955f63a981b922d4cc03b5775b58ba57f02e87eba500e2d010b0863661`
reconstructs all3,166 actual historical/focused identities and preserves574 prior
scopes plus the exact `s2i/p1` restriction, with no live-Main comparison against
the historical c538 receipt. V1 helper and all earlier plans remain intact.

Independent current-data review actual30115 joined0, receipt SHA256
`40a5229f72035e2567e1d6b7168229664318de633b5c4f8749db59aee396ca44`,
verified856 originals and2,542 raw controls/locks using O_NOATIME/full hashes/
patterns/metadata/lineage/default attributes. Root and peer checked the serial
runner against the earlier reviewed implementation; a nonblocking inherited
result-label typo was corrected in new v2 while preserving v1. Only the final
metadata key changes from `gate3` to `gate4`; effecting code is unchanged.
Root review SHA256
`6f79a3715f2b595199d564633517fb47a56091edd4328cef5aa51762b4e0b4f8`
approved this exact command after all preparer/reviewer FDs closed:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/run-closed-gate3-capacity-v2.py --review-sha256 6f79a3715f2b595199d564633517fb47a56091edd4328cef5aa51762b4e0b4f8
```

Actual session8461 joined0. All30 batches passed independent full restore/CRC and
actual child joins, with no observed survivors or monitor errors. All exact
commands, intents, source pins, original metadata, archives, digests and outcomes
remain in `closed-gate3-capacity-actions1/` and the plan's `results/`. Original
locks/WAL/SHM/control/credential/outcome and archive payload/manifest/sentinel data
remain raw. Archived mains/payloads retain every byte and metadata; original
paths/inodes/ctimes are historical. No application/SQL/NFS/security/production
operation occurred.

Fresh post-join rollup `closed-gate3-capacity-final-rollup1.json` SHA256
`9bafd7ad05c63e5c922ed490f097559642ec06659c217a0be1d687b915916c83`
checks all224 newly observed action/outer identities absent, all earlier3,166
identities,575 complete scopes and every stored archive digest. It measures
Home5,956,243,456 bytes, explicitly below the current7GiB planning threshold.
Gate4 remains unlaunched. No logical-byte total is substituted for physical gain.

A parallel source-only budget audit has established that the earlier two715MB
indexed-UI allowances belong to optional `--large-catalog` runs. The exact strict
command does not request that option. The audit is reviewing default web/build/
installation lifetimes and retained DBJ-010 strict-success evidence before any
resource-budget amendment. All required checks and hard launcher floors remain;
the7GiB planning threshold is still in force pending a concrete Root review.
Supplemental maintenance-image listing code is prepared but has not executed,
and no new artifact archival protocol or cleanup is authorized by a path hint.

### Default-run budget correction and actual gate4 launch

The resource audit completed and Root amended the **default-run planning floor**
from7GiB to5.5GiB. This corrects a specific inaccurate assumption: the strict
`check.sh` invocation omits `--large-catalog`, so neither715,091,968-byte benchmark
corpus is part of its default indexed fixture. Those optional benchmark results
retain their original provenance and remain separate validation inputs.
All required tests, the exact strict command, concurrency, security and the
unchanged5GiB Home/384MiB Root hard launcher floors remain.

Source/report audit `gate4-capacity-budget-audit-v1.json` SHA256
`55411d0b093e2fe62a6064d9f4240c292f1dd9294e8d332e735cbbe74d2d0025`
and human-readable audit SHA256
`e2aeb08746e6b34b30c3d198819911ff5a925bc23a394792663efbe3c0d5fa03`
verify the default source paths and actual DBJ-010 strict-success result. That
historical exact command passed all28 phases starting with3,755,204,608 bytes;
23/24 inspected scale-driving files match it, with only the recovery helper's
appended-migration acceptance changed. This is scale evidence, not a current
capacity guarantee. Installation profiles use three temporary environments
removed before web; final build tests retain four other environments. Small
default SQL/browser/publication/report/build artifacts and all those lifetimes
are included in the engineering estimate.

The maximum observed retained backend decrease is3,846,373,376 bytes
(3.582214GiB). A0.5–1GiB incremental default tail plus a separate0.5GiB reserve
gives4.582214–5.082214GiB; rounding to5.5GiB adds about0.417786GiB. Independent
source/report review confirmed those units, all24 source hashes,12 evidence
hashes and three actual report counts, with no counterevidence. Backend net
retention is not sampled peak; cache/link/dependency behavior, schema14 replica
overhead, browser/failure artifacts and ambient writes remain explicit uncertainty.
No absolute capacity guarantee or acceptance is claimed. Root's decision SHA256
`ef3ff738aeb02f704e9ed4f6c5286f6e06942e133ea74149c7b239b372da815f`
records this bounded planning judgment. Optional larger-corpus work requires its
own budget. Prepared supplemental image-listing code remains unused; no artifact
archival protocol or additional cleanup was needed for this default-run decision.

Root ran the read-only final preflight:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/verify-capacity-before-gate4-v1.py
```

Actual67593 joined0; receipt `capacity-before-gate4-final1.json` SHA256
`bc13b1c392d152b8bd51dac536e31bd8d735f542471f361bf7e1fc3d7d77ee7f`
rechecks all3,166 earlier plus224 new archival identities,578 full inherited/action
scopes, fresh argv/cwd/FD/maps/stdin absence, exact protected/historical-zombie
rules, sourced34/harnesscc904 and all13 tools. Measured Home5,951,741,952 bytes
and Root477,417,472 bytes meet the reviewed planning/hard floors. No application,
SQL, original fixture content, signal, mount or security operation occurred.

Final launch review SHA256
`37a94d000552ab745adde5606eb4f092a9a7d1a7432b01d6e93b1b552110c961`
remeasured Home5,951,492,096 bytes and started:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/gate4/revision2/launch.py --source-manifest source-reviewed1.json --source-sha256 eea3aaf354d32f7d3d521d1a0e95df035d5a26b693c61e7ac39445b562cac8f7 --harness-sha256 cc9043e84460f6322716e89986fcadd3d27f284c989610c775bb25270edcd2f8
```

Actual gate4 outer session90773 is live. Its child is the unchanged
`rtk proxy scripts/check.sh --require-web --with-build`. Canonical flat live pin
SHA256 `9024fcd229b09b993394913ba5f7d238caa03ca966c63a0977efff023e91b28d`
binds outer3846349/start93752981, launcher3846350/start93752983 and child
3846381/start93753157. Early checks passed and13,978 selected backend cases
started (52 expected opt-in deselections). Main stays frozen; actual terminal
join, complete gate result and fresh independent source/process/fixture closure
remain mandatory. Both NFS test shares remain untouched and unproved.

Gate4 post-gate observer is now prepared and independently reviewed, not invoked.
Script SHA256
`b2fb3aeec87e28ce92c53e1f8dcb3b4532dc9c90b14cd62b49e0cd8b410f9178`
binds all actual gate4 inputs and reconstructs3,166 earlier plus224 archive
identities from their actual records, preserving578 inherited scopes. Separate
budget decision ef3 is checked byte-for-byte and parsed-object-equal to the bc13
embedded decision and Root launch review; only prelaunch capacity is qualified.
There is no post-gate free-space floor. Root's AST comparison confirms only four
binding/scope coordinators changed and one record-reconstruction helper was added;
all other functions, including process/producer-closure checks, are identical.
Independent static receipt SHA256
`6fab06efc79a77e60a09ebfa8d580b9123c1d4f6d02d927d82f8c5c3c707d811`
found no blocker after verifying13 named inputs and the complete actual scope/
identity set. Its nonblocking README units nit is recorded: the optional images
are715,091,968 bytes each (about715MB/682MiB), not715MiB; all code and budget
arithmetic already use correct bytes. No input/guard/concurrency/check change
follows from that label. Actual90773 terminal join and a new outer-exit receipt
remain prerequisites to executing the observer and to any acceptance claim.

### Gate4 integrated regression checkpoint and source-only acceptance review

The same actual90773 run has passed all20 existing
`tests/unit/test_database_job_process.py` cases and all5
`tests/unit/test_mcp_acceptance.py` cases. The atomic readiness producer and MCP
route-expectation corrections therefore hold in the integrated run. At the latest
Root observation the backend suite is about80% through, entering server tests;
there is no actual terminal return yet and web/build phases remain unproved.
These partial results do not establish a complete green gate.

Independent completion preparation v3, JSON SHA256
`c66f046253f2fcf48a576982156d3fd28ce965ca5db713234752d96b95c40fbf`
and readable MD SHA256
`b7cd8784084a2336e9678c1899dc04fbe8e7eb9845536b8e16c7c104c94fe651`,
maps all5 task requirements and4 acceptance criteria on frozen sourced34.
All49 earlier implementation/test/contract pins and13 supporting receipts still
match. Exact1,270-path c538-to-d34 comparison changes only the atomic fixture
producer file, without kind/mode changes, added paths or removed paths. Its
50 current selected source pins and29 receipt pins find no new material source
gap. Root reviewed the mapping and its explicit resource-only documentation,
legacy guarantees, remaining provider/execution/UI work and missing final checks.
V2 and all failed attempts are retained.

Complete strict gate90773, its actual outer return and reviewed fresh source/
process/fixture closure remain required before canonical Completion and local
delivery. A mutable commit-description draft records those checks as pending;
it is not a commit or acceptance. Source remains frozen, STG-002 in_progress,
STG-003–008 unstarted and both supplied NFS exports untouched.

### Gate4 actual late failure: original-model corpus assertion

Actual tool90773 returned exit1 (terminal chunk ef1cef), not a wait timeout.
The same strict command passed13,978 backend cases/52 opt-in deselections in
3386.99s, wheel build and all three locked installations, web contract/lint/types/
fixture-driver checks,61 unit files/4,665 cases and the combined95 unit/component
files/5,051 cases, production build,16 source-browser cases and actual zoom.
The combined suite includes unit cases; these counts must not be added as unique
tests. No full-gate pass follows from those successful phases.

It then failed in the first real API React read fixture, workspace
`.scratch/web-read-fixture-6j54p46o`. Actual
`root/browser.log` SHA256
`c2bcbb0838c025eafd325a46cd4b13139f32586bd2745bacd1f70bd95470e69e`
reports1 failed/7 passed in17.8s. The sole failure is
`web/test/read-api/read-api.spec.ts:69`, original-model roundtrip: its exact
display expectation is942 validated original Python examples while the UI
renders983; both expect and observe4 independent incorrect wires refused.
The prefixed profile and subsequent indexed/job/database fixtures and final
build smoke were not reached. Preserve that distinction and the failure log.

Root's actual outer-exit receipt SHA256
`f57948601e3ddf15cc418347bf008e74c3905c4114543a959ac80cb0b157265d`
binds result SHA256
`4c5ca79fabbab3371e6b4f9cde407a90f5696574d5f9f5adeac6727266bc4631`,
post-child SHA256
`939153b5e1bb014e7373979120def6fa0699b63143ac874514862e76f30973bc`
and gate log SHA256
`bd3134f9f58a2efc4d2f99c5682e0d0a7d2dbfbb978a3c0013e28deff0e11ecf`.
The child monitor reports no errors and unchanged relevant source. Saved API
drain/listener flags and browser close logs still require fresh process proof;
an outer return alone is not executor closure.

The prepared b2 observer's failed mode intentionally accepts only failures
before web, so it must not be used or weakened to classify this reached-web
failure. A new observer is being prepared for this exact reached cohort, retaining
full source/tools/argv/environment, all historical/current identities, inherited
and new web scopes, protected identities and actual lifecycle evidence. Root and
independent review precede execution. Until fresh closure passes, source stays
d34-frozen. Independent source/log diagnosis is deriving the exact983 corpus and
preparing a one-assertion correction, while a separate source-only lane plans
bounded fixture capacity for another complete default strict run. No source
patch, new runtime, cleanup or next-task activation follows merely from diagnosis.

Root and independent static review passed the new failed-reached-web observer,
script SHA256
`cce8a704cc4c4b801d7b3a1d3c48c14b463d9b1cf7d2f2140e4fff2dd4b5a174`.
Root checked all17 named inputs and confirmed23 shared functions unchanged;
independent review SHA256
`dd978e480a187a6ab1b3d9c08e235d6ed4eeffddf2ff40f1e718d3d11126fe95`
and Root review SHA256
`3d6889eaab9f802f8b62261b6e55bcd5bcd2663ea8918cbff5d7ede15459d980`
remain retained. Actual invocation:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/gate4/post-review/verify_failed_reached_web1.py --mode failed-reached-web --verifier-sha256 cce8a704cc4c4b801d7b3a1d3c48c14b463d9b1cf7d2f2140e4fff2dd4b5a174 --output /home/tyler/Projects/hfcache/.scratch/stg-002/gate4/post-review/failed-web-verification1.json
```

Actual99863 joined1. Observation receipt SHA256
`a5fbf07bbf541d98307a347ba833b299ce6f0d86e716d7eb5f5b9242b1d43003`
held on one unreviewed added artifact root,
`web/.artifacts/functional-phase-DJYIPO`. No fresh whole-scope closure or
acceptance follows. Independent retained-inventory analysis finds108 new direct
roots and exactly this one unclassified web artifact. Current source traces it
to `check-functional-driver-tests.ts` invoking `driver.test.mjs`'s exact phase/
inode-corrob test, which deliberately retains original/replacement files and a
symlink rejection case. Its actual19-pass test report is retained. A separate v2
observer will bind this exact owned path and saved metadata/source/report;
unknown-root/process checks remain intact and no broad prefix exception follows.
The failed observer and all original records are preserved. Main stays d34,
with the count correction prepared only in scratch pending successful fresh proof.

### Gate4 fresh stopped proof and exact count correction integrated

The separate v2 observer adds only the exact source-traced phase directory and
its saved identity, backed by six current source/report hashes. Its27 other
functions are unchanged; no prefix, process, historical-zombie, protected-owner,
source/tool/environment or acceptance rule changes. Root verified27 named inputs
and the exact19-pass TAP, and independent review SHA256
`b7f4dc0aec066a491702bef17da155c91df294d2242011457d0ea3dd99a9fd99`
passed. Root review SHA256
`b2acbf5bcd315b5fe1db1203681336c1c92451bbebeda7957118ac7eec8960e8`
retains the initial over-specific receipt-status assertion that stopped before
writing or invoking anything, then the exact corrected peer-status check.

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/gate4/post-review/verify_failed_reached_web2.py --mode failed-reached-web --verifier-sha256 1272b02aa9bbe93df3da0b0a10f7cc525448f535d92fc43148b4ebe84b94ee3a --output /home/tyler/Projects/hfcache/.scratch/stg-002/gate4/post-review/failed-web-verification2.json
```

Actual51863 joined0. Receipt SHA256
`ca7ecffae45ec84c1e45668fc64a99f025b19bf2dd6285a3865d95261307cc90`
reports `STOPPED_GATE_FAILED_AT_FIRST_READ_FIXTURE`: all1,204 actual gate birth
identities and3,390 earlier identities freshly absent,688 full inherited/new
scopes checked, zero matching descriptors/maps, known stdin HTTP workers absent,
and the exact protected-owner/historical-zombie rules preserved. Source remained
d34 at observation. Actual API/listener lifecycle records and reached browser
receipts are retained, including their existing limited close/fallback ambiguity.
Gate acceptance/success/required-validation-complete all remain false; no
universal executor-grace or unrun phase success is claimed.

After that fresh proof, Root applied the reviewed one-line942-to-983 patch:

```sh
rtk proxy git apply .scratch/stg-002/gate4-read-fixture-diagnosis-v1.patch
rtk proxy pnpm --dir web exec prettier --check test/read-api/read-api.spec.ts
rtk proxy pnpm --dir web exec eslint test/read-api/read-api.spec.ts
rtk git diff --check
```

Patch SHA256 `779d6eeda8be537aaa8aee00a9ba5bd6e14c6288c63c0ccecb93c18993c485d8`
matches preimage89df4d1e and resulting candidate
`5d2b075e1fb68edef4ab3598a9ac1efa3526ff4099abd6bd6383f0906f7fbffe`.
Prettier actual17103 and ESLint actual42869 both joined0; diff check0. Independent
source/report derivation is six original goldens plus977 serialized positives,
compared with the prior936 positives:41 additions, no removed examples, and all
2,000 negative wires retained. The exact four original malformed-wire refusals
and every other test byte, timeout and security assertion remain unchanged.

New1,270-path relevant source identity is
`6b77da4d300a8545efe3d83a3213bcbb97562c07aba2d4eb9b67eabbe426f712`;
manifest `source-after-read-count983-1.json` SHA256
`cd5e7d8ed1b23ab7fec04a8dc7e4a7618541867f37f59ad4a073abf5868a0d4d`.
Exact comparison with d34 changes only
`web/test/read-api/read-api.spec.ts`; paths, kinds, modes and Git parent remain
unchanged. Product behavior/contracts, human guides and ADR/invariant dispositions
are unaffected by this test expectation correction. Agent records remain separately
mutable. Main is now6b77-frozen for the focused whole two-prefix read fixture and
the required complete strict rerun. Launcher and bounded capacity-inventory code
are being prepared for review; no focused runtime, inventory or archival action
has yet run. Both test NFS shares remain untouched and STG-003–008 unstarted.

### Whole real-read regression passed after correction

Root held the first unused focused launcher during static review: its metadata
size scanner materialized a directory with `os.listdir` before enforcing the
entry bound. Frozen v1 and peer finding db6f59ec remain retained. The new v2
changes only the evidence BASE and a context-managed streaming `os.scandir`
iterator, refusing the entry limit before stat. Root independently confirmed all
other executable bytes unchanged. Peer review SHA256
`cd03a851b1e3948cc4e089949a6f1f3b55d099649e1890f7f6f74a8ee42d6da2`
passed; Root review SHA256
`624c7e89d67cc4e0d374e994085e8ee768045e0553063adf1821303a5ff1842f`
measured Home2,111,582,208/Root472,485,888 bytes and reserved a256MiB engineering
fixture forecast. Source6b77/cd5e, prior actual stopped proof ca7, all13 tools,
original tool resolution and unchanged environment/security/cache/concurrency
were pinned. No application/runtime ran from v1.

Actual launcher and its unchanged whole-fixture child:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/read-fixture-count983-focus-v2/launch.py --harness-sha256 8f022bd54fd88092596136cba88624cef78437a62acb8cc9d04eb6918f6d9842
rtk proxy uv run --locked --extra server --extra mcp python scripts/check-web-read-fixture.py --workspace .scratch/web-read-fixture-stg002-count983-v1
```

Actual44698 joined0 and child0 in32.61s. Both root and `/management` profiles
passed all8 existing browser cases each, with no changed selectors, negative
checks, timeouts, authentication or sandbox policy. Summary SHA256
`22e88eb4acd55dfabd88122421074d40ddccacab27a84b3d764bf37ecb1c9366`
matches the two API evidence records, each with116 observations and recorded
API/listener drain. Source remains6b77 and monitor errors are empty. Complete
post-run metadata size is22 directories/102 entries/81 regular files and
2,015,232 allocated bytes, with no holds. That is a final size under the forecast,
not a sampled peak or whole-host growth claim.

Root's actual outer-exit receipt SHA256
`6ebb8af28cfd5d5e5cff770e7c4cdfb4f53a14979ee093bebf15090a8ef5f6cc`
binds launch SHA256
`27fa3ee72b35f61b5b9563a13499bc70db64cb30b6704c0c66bde998f08627a7`,
result SHA256
`50da7ff944abf00402b97f595376c96ef0bc39ced56f7b67b544ad8cb53c185d`
and post-child SHA256
`edf8e2e5e25d21bf4d2d04cf70edc097c4af6cd5f02ebd9834c653cfa1264f91`.
Fresh full scoped/current-plus-inherited process and role-appropriate API/browser
closure still remains required. A new observer is being prepared from the actual
44 distinct focused PID/start records and all4,594 inherited actual identities,
retaining688 prior scopes plus this new workspace/runner. No full-gate acceptance
or generic archive-executor grace follows from this focused result.

The bounded metadata-only capacity lister is prepared and peer reviewed but has
not run. One uncharged in-scope root stat was corrected to its counted wrapper;
old code7d3 and prepared reviewbe939 are retained. Current script SHA256
`a3927e597b0e22b30518bbb4b59f2f0219fd1a2dcc78b7cb822b3fe8d006c40f`,
inputs SHA256
`a9b5214faf5d5fe1a8a626f50129b74533c7575b9b52407309cb705f27f3ac83`
and peer review SHA256
`a983db81912c5dca19317fa90a06c1cc539badefa226aef3cd0a49c4e975206d`
await Root review, fresh post-focus closure and an exact serial slot. Only four
known prior p1 roots and source-matched positive image templates are in scope;
no original content/SQL/locks or inventory/action has run. Capacity remains
unknown; no archival authority or lower gate floor follows. The complete strict
gate5 still requires its reviewed5.5GiB default-run budget and all required stages.
STG-002 remains unaccepted, later tasks unstarted and both NFS shares untouched.

### Fresh focused closure and actual bounded capacity inventory

The initial focused observer941da71f remained unexecuted. Its literal-heredoc
invocation failed Root's actual parent-argv probe: Python/rtk argv were clear,
but Bash retained the scoped BASE in its command. Probe SHA256
`1b5bcb31a8ec3b76b4c8cc6f5cfdcf2ab2750a5858630c5597169ab3ddff805d`
and independent hold SHA256
`faf0dcfc2f02087586bc054e714a6f7eb158d3a8785ca137b5478fbd2693bd71`
are retained with semantic review97ac95a8. No observer ran from that recipe.
The sibling entrypoint preserves all691 scopes and all verification functions;
only its output-leaf CLI and `re` import change. Root checked its canonical code
path lies outside every scope, avoiding the caller self-match without a parent
exception or scope removal. Peer review59f7b258 and Root review810e1ad8 passed.

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/read-fixture-count983-post-review-v1/verify_post_focus1.py --verifier-sha256 e754abaf7bd947dc3bd1af03e0742943ae5414e2c7996dfbd9dfe75857abe000 --output-leaf verification1.json
```

Actual88333 joined0; receipt SHA256
`e214b2c4bb95cda53bdb42811a197098a07af9326d75dbc93c737117c193216a`
reports `PASS_WHOLE_REAL_READ_FIXTURE_AND_FRESH_CLOSURE`. Current source6b77 is
unchanged. All44 focused and4,594 inherited actual identities are freshly absent,
all691 roots are covered and no descriptor/map or known stdin-worker survivor
exists. Both8-pass profiles' actual lifecycle records are checked. The limited
read-only browser close/fallback ambiguity remains explicit; gate/stage acceptance
is false. No stale d34 whole-gate verification is invoked.

After all other lanes closed their files, Root reviewed the complete corrected
metadata lister and15 current producer hashes. Serial-slot review SHA256
`8591ac51375ee489e006ba0cc859a515a57bf22d56b727c446de15bb3283a896`
binds current e214 closure separately from historical d34/ca7. Actual command:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/gate5-capacity-prep-v1/list_metadata.py --script-sha256 a3927e597b0e22b30518bbb4b59f2f0219fd1a2dcc78b7cb822b3fe8d006c40f --inputs-sha256 a9b5214faf5d5fe1a8a626f50129b74533c7575b9b52407309cb705f27f3ac83 --review-sha256 8591ac51375ee489e006ba0cc859a515a57bf22d56b727c446de15bb3283a896 --closure-leaf failed-web-verification2.json --closure-sha256 ca7ecffae45ec84c1e45668fc64a99f025b19bf2dd6285a3865d95261307cc90 --output-leaf inventory1.json
```

Actual22584 joined0. Inventory SHA256
`eff4dcdb334a0ae41aad601539e00922ded93a1317b151b8a3b9842a44627f9b`
is5,213,991 bytes:1,096 rows/6,364 facts over four complete finite-map attempts,
139,280 charged stats, all limits respected. Independent receipt-only assessment
SHA256 `fb5249ab97b5f670c579209801b121208cfefccf430d2168f26669cd4e7f4225`
reconstructed every row/fact and found no inconsistency, hold, instability or
inode alias. Of1,052 present distinct images,912 meet prospective metadata
conditions:332 named sealed outputs/361,512,960 allocated bytes and580 derived
outputs/633,208,832 bytes.44 images are absent;140 present images remain excluded
by16 native WAL/SHM-missing sets. All3,288 image-sidecar facts report absence.
These are metadata upper bounds, not current seal/phase/SQL validity or free gain.

Measured Home2,099,789,824 bytes is short of the unchanged5.5GiB planning floor.
Even adding the entire994,721,792-byte prospective subtotal and a historical-like
1,726,681,088-byte standard plan leaves a conditional1,084,387,328-byte gap before
preservation costs/sharing. Root therefore retained all limits and commissioned
additional source-mapped candidates instead of asserting sufficient space. No
fixture data changed during the metadata inventory.

### Standard Gate4 current-file capture completed; actions unstarted

The source package `capacity-closed-gate4-v1` retains all14 common function ASTs
and byte-identical archive/restore/CRC functions. Only BASE/scope/qualification/
source/closure seams differ from accepted G3. Its current helper reconstructs
all4,638 actual identities and691 roots from e214 before the unchanged guard,
then adds exacts2j/p1 as a restriction. Executed d34 and current6b77 remain distinct.
Peer source review SHA256
`c5cf71748451217844fb443d53dde8591349fbacdddfe8845f9c545126a43214`
and Root capture review SHA256
`6c0d2e3a5ce6f4f15fd80ecd1d6a56a33a7ea05df4933fef062196be4ec95eb0`
passed. Root authorized only exact original hash/metadata/control capture:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/capacity-closed-gate4-v1/prepare.py
```

Actual81799 joined0. Manifest SHA256
`822ffb01cb6f1c5a8d446f704eed9618bb6b3104b71ee1b10deaa0d2086e7b0c`
captures856 rows (13 known measured payloads/843 WAL0 database mains),30 batches,
1,726,889,984 logical/allocated bytes.177 candidates remain raw/excluded:
43 selected-API paths,24 missing owner locks,109 missing/nonzero WAL/SHM cases
and one unknown lock format. Largest batch65,568,768 bytes; row limit48 and
maximum per-action transient203,423,744 bytes remain unchanged. Source/closure
and fresh guard were checked before capture and after original FDs closed.
No archive, unlink, SQL, application or NFS operation ran. Independent exact
current-custody verification of this manifest is authorized read-only; Root will
review that result and the concrete serial action runner before any preservation
action. Current Home after capture is2,079,031,296 bytes, not a free-gain result.

Additional source-only map3e10f51f identifies17 new current-test families/52
templates and separately source-version-pinned accepted STG001 candidates.
Older g12/g15/g16 scopes remain withheld without exact current closure. Existing
inventory/rules remain unchanged, source.sqlite/coupled recovery/native originals
stay excluded, and no extra inventory or standalone-image action has run.
Stage3 remains active/unaccepted; STG-003–008 and actual NFS/provider work await
green local STG-002 delivery.

Independent current-custody verification subsequently passed. Exact command:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/capacity-closed-gate4-v1/verify-current1.py --script-sha256 bace530edaf2f8bf2fc161b415b598d0c836b4a5a1b4e8338ee121f1f5eab5ec
```

Actual70755 joined0; receipt SHA256
`8f2dd5778ce400542f38aa0fa8c866f7514cff8fab9a39fc6654688591470a83`
reports `PASS_CURRENT_MANIFEST_CUSTODY`, zero failures. All856 payloads,869 locks
and1,686 controls matched complete hashes/native patterns, metadata including
atime, named lineage/custody and default GID/attributes:3,411 validations over
3,398 distinct paths. Every returned original FD closed before the final guard;
both fresh guards retained all4,638 identities/691 inherited scopes plus exact
action scope, with no descriptor/map survivor. No SQL, application, lock change,
archive or unlink ran. Root is preparing the exact30-batch serial runner for
review before any action. Standalone artifact byte roles and the bounded
additional source-mapped inventory remain separate source preparations.

### Standard Gate4 owned-fixture preservation completed; final closure pending

After current-custody verification, Root reviewed the exact serial runner and
independent source review. Root review SHA256
`c112299c5890eab68dd832699515f7952e9ec863e4c4b600ecd66aab8c1ab9bd`
authorized only the 30 manifest batches:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/closed-gate4-capacity-actions1/run.py --review-sha256 c112299c5890eab68dd832699515f7952e9ec863e4c4b600ecd66aab8c1ab9bd
```

Actual30114 terminal exit0 completed all30 batches. Result SHA256
`e38b093763ac5d9211a72120b255df4df5d977e5014140796afac2cb09788fdc`
reports `ALL30_JOINED_PASS`; all actual child exits and full-batch outcomes passed,
with no monitor errors, survivors or post-join failures. Full independent restore,
metadata/default-attribute checks and gzip CRC completed before exact original
payload unlinks. The856 original payload paths are now historical and absent;
verified archives retain their bytes and metadata. Original locks, WAL/SHM,
credentials, JSON controls, outcomes and177 exclusions remain raw.

Actual outer-exit receipt SHA256
`101f258c29dde44d279ae275cda2cb43af60c50a88eb264ee18d536afcd9c0ec`
binds the terminal tool result; it does not establish fresh global closure.
The new sibling observer is being prepared to recheck current source, all old
and new process identities, full scope, raw controls and archive custody.
Measured Home availability increased from2,073,632,768 to3,685,253,120 bytes;
Root availability was472,485,888 bytes. This remains below the unchanged
5.5GiB Home planning floor. Additional bounded metadata inventory and explicit
standalone-byte preservation remain pending. Gate5 has not launched, STG-002
remains unaccepted, and both authorized test shares remain untouched.

### Fresh preservation proof and additional metadata inventory completed

The sibling observer passed Root and independent source review. Root checked
all227 source/outcome pins, the unchanged NOATIME reader, the disjoint actual
4,638 prior plus217 new process identities and the full694-root union. Its code,
output and CLI paths lie outside every data scope; no guard exception was added.
After every other agent closed its files, Root invoked:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/closed-gate4-post-review-v1/verify_final1.py --script-sha256 a7036707522400eb62a79f19880d1eb082c290ecff8b380873bd0e6d95c82bfe --output-leaf verification1.json
```

Actual31675 joined0. Receipt SHA256
`261ac32dd138171399b94cac91bbaeae6e2a50dbcdcbdf50bff84c70b3c38d39`
reports `PASS_ALL30_PRESERVED_AND_FRESH_POST_OUTER_CLOSURE`:4,855 actual identities
absent before/after the unchanged full guard,694 scopes,856 original payload
paths absent,2,542 raw lock/control paths unchanged and30 current archive hashes
and metadata bound to their earlier complete independent restore/CRC proofs.
All original FDs closed before the final guard; source6b77 and13 tools matched.
Original payload inode/ctime remain historical. This is owned-fixture byte
preservation and stopped-process evidence, with gate/stage acceptance false.

The additional lister retains all19 reviewed helper ASTs and the same limits,
adding source-version-specific fixed templates across five already covered
pytest roots. Root serial review SHA256
`6a1814ed0a6c6b5215e5f791d5b04a1b8b33b0958fdc798321901db24573e4db`
binds the new261ac current proof separately from its historical e214 input:

```sh
rtk proxy /home/tyler/Projects/hfcache/.venv/bin/python -I -S -B /home/tyler/Projects/hfcache/.scratch/stg-002/additional-inventory-v1/list_metadata.py --script-sha256 b773cb96ac8187d7a0ba929c1adb28ee66279ee59d6ff7600573ea7719390e7b --inputs-sha256 c18bae7b331a165fd9e70105f651a43d54fe1646e5967561c7b7fc7359252f68 --review-sha256 6a1814ed0a6c6b5215e5f791d5b04a1b8b33b0958fdc798321901db24573e4db --closure-leaf verification1.json --closure-sha256 e214b2c4bb95cda53bdb42811a197098a07af9326d75dbc93c737117c193216a --output-leaf inventory1.json
```

Actual57532 joined0. Inventory SHA256
`d67dbdaf25df48eefdcb426682f087cdf641d8e8cc2b1294260ffc7e55c7b211`
records600 rows in3,135,728 bytes. Its prospective metadata subtotal is
555,384,832 bytes:347 named sealed outputs/356,122,624 bytes,179 derived outputs/
194,285,568 bytes and five unsealed native backup snapshots/4,976,640 bytes.
No original image/manifest content, SQL, lock or application was opened. These
are upper bounds, not validity, phase completion, deletion authority or free gain.
Independent receipt-only reconstruction and duplicate-path comparison remain
pending. Even the optimistic combined upper remains below the run budget.

Gate5's source-only harness clone is prepared at `gate5/revision1`, manifest
SHA256 `d3305d6d876e85417660c4eb4929eeefa45003631abf9ab956b90adfe66a973b`.
All four scripts normalize byte-for-byte/AST-identically to Gate4 after only
BASE/TEMP/pytest path substitutions. The first preparation used system Python3.12
and failed parsing unchanged Python3.14 exception syntax after writing two source
files. A second empty-state assumption failed before any write. Both attempts
are recorded; the project3.14 preparation verified those exact two files and
created only missing artifacts. No runtime root, reservation, source capture or
gate launched. Fresh source/tool/capacity review and peer review remain required.
Explicit standalone-image preservation and source-mapped disposable build-output
capacity work continue independently; both NFS exports remain untouched.

Independent receipt-only assessment subsequently passed: SHA256
`4bc84f9413f53b0d27772ccf86f0cce2ba38fa439cdf20e8036363f204bc3e19`
reconstructs all600 rows/4,365 facts/132 fixtures and all source profiles and
summary predicates. No held/unobserved facts, aliases or partial coverage occur;
reported counters remain within unchanged bounds.21 present images with sidecars
remain outside the potential set. Comparison with the independently reconstructed
first inventory finds no exact image-path or recorded image-inode overlap.
Combined potential is1,443 distinct images/1,550,106,624 bytes. Adding every byte
to the saved261ac Home3,678,646,272 measurement would still leave676,827,136 bytes
below5.5GiB before preservation overhead. This remains optimistic arithmetic,
not recovered space, current file qualification or action authority.

Gate5 harness peer review SHA256
`8e3751d78ef48ca6e35abcd0753b3980616d0f698ffb50d5280abbab4af29be6`
subsequently passed all six pins/modes and four normalized byte/AST comparisons.
Root then double-captured current source without launching the gate:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/gate5/revision1/pin_source.py --name source-reviewed1
```

Actual tool chunk af3dbc exited0. New manifest SHA256
`863f6ae6957d50a5b29d59d8c3e95e12cc09f266449c120ea7eadc51460138ed`
retains identity6b77: all1,270 rows and Git parent equal the earlier cd5e snapshot;
only capture time differs.429 agent documents remain separately mutable. Root
source review SHA256
`05c314696ff7a7e6859d4422dad64aa8826d18e4a901efde0a1c3fa6d1f0fdf2`
records no launch authorization. Fresh13-tool qualification, actual sufficient
capacity, current full process/fixture closure and Root launch review remain
required. No runtime roots, reservations, application or test started.

### Explicit standalone image capture completed; archival actions unstarted

The new artifact protocol preserves native-main qualifiers and the reviewed
full independent restore/CRC-before-unlink core. It separately qualifies exact
source-mapped standalone images: current manifest/image SHA and strict integer
size binding for sealed copies; a new current-byte custody seal for derived
copies. Neither grants historical phase or SQL restore authority. Raw manifests,
proposals, locks, WAL/SHM, credentials and outcomes remain outside unlink operands.
Root independently confirmed all13 prior common-function ASTs and mechanically
normalized archive bytes. The first frozen source was held on optional deeply
nested JSON raising RecursionError; all eight original files are preserved.
The narrow optional-only catch correction leaves mandatory manifest and custody
failures as holds. Corrected peer review SHA256
`7d2ffa206271ca91498fc2d84220a6a07189d7496d2003ed7f861b1171a3f901`
and Root source review SHA256
`d61797945fb7deb22d645b58b16e8f57967cce2dbc5b9abd881664c410a660a8`
passed. With every other agent's tools joined and FDs closed, Root authorized
only current-file capture, review SHA256
`807f558f9831c5ab539caea36eba9f62ae8323de6ee3186384c3eef8fda1e59b`:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/standalone-image-preservation-v1/prepare.py --script-sha256 b2fb70e9e333956fb016bac8e117636233880317238c004dde97c12819a595c9
```

Actual52038 joined0. Manifest SHA256
`b7d18fca430bd25eceb828666fabaabbee1fd71db8ca95c7b4fbe493871cf2d2`
captures888 images/19 batches/970,539,008 logical and allocated bytes:308 sealed
and580 derived.24 candidates failed artifact/control custody and remain raw;
diagnostics are retained. Maximum batch54,165,504 bytes/48 rows;63MiB/48-row/
2GiB protocol limits remain unchanged. Both fresh4,855-identity guards passed,
preserving694 inherited roots plus four exact p1 restrictions (696 distinct
scopes). Every original FD closed before the final guard. Actual outer receipt
SHA256 `3654baaa3b8854b021f244b7db5affb6ddc58d4c7744531e8ed5e1a19b3a6d18`
records the real join. No archive, unlink, SQL, application or NFS action ran.

The artifact manifest is49,554,098 bytes. Its new independent custody reader
therefore needs an explicit64MiB named-manifest input bound, with Root binding
the actual size/SHA; its16MiB report and all payload/batch/total bounds remain
unchanged. Concrete source is prepared for review before any original read.
Actual Home availability after capture was3,613,061,120 bytes; captured bytes
are not recovered capacity. Archival actions remain unauthorized pending
independent current-custody and exact manifest/action review.

The separate disposable-build source map identifies only four accepted STG001
per-test environment leaves; their current existence/size remains unknown.
Wheels, exported source, requirements, identity records, logs, controls and global
caches stay outside proposed cleanup. Source review held an unnecessary readlink
that could update link atime, then a nonsymlink permission rule applied to normal
0777 symlinks. Both source freezes are preserved. Root removed target-text reads
and limits the writable-mode check to nonsymlinks while retaining UID/device
checks for all entries. Corrected metadata lister39fa9d2c is source-only and
awaits final peer review; no environment walk or cleanup has run. Main remains
6b77-frozen, STG-002 unaccepted and the full Stage3 goal active.

### Independent artifact custody passed; disposable environment inventory completed

The concrete sibling custody verifier binds the actual49,554,098-byte artifact
manifest and uses its explicit64MiB input cap; report remains16MiB. Root reviewed
the complete verifier and unchanged NOATIME reader, current artifact qualifiers,
all original FD closure/error paths and guard scopes. Peer review SHA256
`c6880bd8eeec2615d58a84a8d42610110160de753af30d72f9f19ff28d48975c`
passed. Root's serial read-only review SHA256
`562c6a7ac775a0119a0ce20989b1bd86e5af7c9fd0cd53f5b7c4da03bb0f052d`
authorized only:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/standalone-image-custody-prep-v1/verify_current1.py --script-sha256 15638df4b3f390892ed33880eca0588f49de16a025253d2c1b5464d4792640ae --manifest-sha256 b7d18fca430bd25eceb828666fabaabbee1fd71db8ca95c7b4fbe493871cf2d2 --common-sha256 13b39b277117e9c0649cadd134bc0f72194ff8eff7d8a72f9270b78b6f3c553c --expected-rows 888 --output-leaf current-custody-review1.json
```

Actual32453 joined0. Receipt SHA256
`db859823c0ee5fff308da3512862cbf8aed0936bf23860de5c7ea203082c831d`
reports `PASS_CURRENT_STANDALONE_BYTE_CUSTODY`, zero failures:888 payloads/
970,539,008 bytes,7,856 lock and2,264 control validations (11,008 role entries,
not distinct-path counts), plus all888 absence/manifest-binding/new-seal checks.
All original FDs closed before the final inherited4,855-identity/full-root guard;
no opening/revalidation/close uncertainty occurred. Actual outer receipt SHA256
`88240de61718f80b7f045c8f7980e48e3e0d4409362a6e4e98e76ee3e1756c3c`
binds the tool join. A19-batch serial runner is being prepared; archival actions
remain unauthorized until its exact Root/peer review.

Disposable-build metadata source review also found a pre-increment bound issue.
Root preserved the third held source and moved checks before directory dequeue/
open and entry iteration/count/stat. Exhausted global budgets skip later-root
probes; exact-cap partial coverage stays conservative. No limits increased.
Corrected peer review SHA256
`da993d1f690a910c33a4fbc8c0ebc848155ecfdeb72c99f4b644d995b553a631`
and Root source/serial reviews passed before the first environment walk:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/disposable-build-capacity-source-v1/inventory_metadata.py --script-sha256 ac9ac614804969126933986953eaeb75f1367c6d7e14388c9647402e1f2360ce --map-sha256 03be2604c3207a0f83940fd1979050268c1facaaa3fd252958fa82f8a2080d70 --review-sha256 7a3507e094ff4c0c939fc015639102ff3ac562f4c9a1de6fb2c0d1c2541a95c3 --output-leaf metadata-inventory1.json
```

Actual48999 joined0. Inventory SHA256
`f60b4789886b85b10541b4ca305c46adb39b51ae6af7937f1645077c32831ba1`
completely observes all four expected environments:2,062 directories/16,539
entries,14,461 unique regular inodes. The all-selected-hardlink allocation upper
is315,281,408 bytes, plus1,798,144 directory bytes; no shared hardlink allocation
is counted as gain. Each tree retains one hold: its exact empty0666 `.lock`.
Those original lock inodes remain raw; no chmod or cleanup ran. Symlink target
text was not read and no application/SQL/proc/guard operation was performed by
this metadata-only walk. Independent receipt-only assessment remains pending.

Measured Home availability is3,595,866,112 bytes. Even adding all970,539,008
qualified artifact bytes,555,384,832 additional metadata-potential bytes and all
environment/directory upper bounds gives only5,438,869,504 bytes,466,710,528
below the5.5GiB plan before archival costs or further holds. This is optimistic
planning arithmetic, not recovered space. An optional asynchronous user request
asks for2GiB additional Home free space while authorized fixture work continues;
it grants no host change or unrelated cleanup authority. The complete strict
gate remains unlaunched and Stage3 acceptance remains false.

### All19 explicit artifact preservation batches completed; final proof pending

Root and peer reviewed the exact runner, all current source/custody/outer
bindings, seven unchanged utility functions and complete prior serial/outcome
checks. Peer review SHA256
`3af99b604d6acd62ddbdc3d31d79858599de2203cd6cc370406aad26f7ceab26`
passed. Concrete Root review SHA256
`1d99a871857c0088f4a0249a2e0d5b3f027219ab60df20906b697a9411b48576`
authorized only indices0–18 of the captured888-image plan:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/standalone-image-capacity-actions1/run.py --review-sha256 1d99a871857c0088f4a0249a2e0d5b3f027219ab60df20906b697a9411b48576
```

Actual50742 terminal exit0 completed all19 sequential batches, result SHA256
`5f2c5293f1cd63a998516264923daeeae2050f1b73f3d0fa00c2ffaccc600f23`.
Every actual child exit/result/full-batch outcome passed with no survivor,
monitor error, source drift or post-join failure. All888 exact original payload
names were unlinked only after independent restore/hash/metadata/default-attribute
and full gzip CRC checks. Original payload inode/ctime are historical. Raw locks,
controls, manifests, proposals, sidecars, credentials, outcomes and24 exclusions
remain retained. No SQL or historical phase authority is inferred.

Actual outer receipt SHA256
`0082f2061a8314d0b7499cf1b29a2fe0da53fd8c165c7632f50be82c21d54685`
binds the terminal join. The144 sampled batch births plus runner/outer identities
are146 distinct new records; with4,855 inherited records the next observer must
reconstruct5,001 actual identities and freshly check all inherited/new scopes,
current source/tools, raw controls, original-name absences and archive custody.
That independent post-outer proof remains pending; a sibling observer is being
prepared. Actual joins do not replace it.

Home availability increased from3,594,854,400 to4,352,380,928 bytes, a measured
net757,526,528-byte increase. Root availability was472,440,832 bytes. Space remains
below the unchanged5.5GiB planning floor; full Gate5 has not launched. The optional
external-space request remains pending while the additional531-image protocol
is prepared source-only. No original read/capture/action of that new set is
authorized by preparation. Build receipt-only assessment790c8f47 passed its
recorded inode/counter/hold arithmetic; all four `.lock` holds remain raw.
Stage3 remains active/unaccepted, STG-003–008 unstarted, both test exports untouched.

### Fresh post19 preservation/source/process proof passed

Root and peer reviewed the sibling final observer against all153 source/outcome
pins, the actual4,855 inherited plus146 new disjoint identities and700 derived
fixture/evidence scopes. Its source/output paths lie outside all700 scopes.
The first freeze was held because its README promised tool checks before/after
while executable code checked actual tool binaries only at the start. All four
first-freeze files and the finding are preserved. The corrected observer adds
only a final13-tool equality loop after all original FDs close; other executable
bytes, proof bindings, scopes and unchanged guard rules remain exact. Corrected
peer review SHA256
`5f651f371641778f0e494b2f3adcdbfc4155008e7a4627beb05a69d1063c92be`
and Root serial review SHA256
`c13b07231ea274505ee5d3b76876dc986d0e93f7f6c8302b1ef950403c779f77`
passed before this read-only command:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/standalone-image-post-review-v1/verify_final1.py --script-sha256 f8199fc17d679257d6446e5b445462e098076b61e2541c7dcb8d31b2ab45cf8d --output-leaf verification1.json
```

Actual11139 joined0. Receipt SHA256
`5918d0d9bb5e4d1b35b703e400efca547b1f228704756f513efcdcdbaaac720a`
reports `PASS_ALL19_ARTIFACT_BYTES_PRESERVED_AND_FRESH_POST_OUTER_CLOSURE`.
All5,001 recorded identities are freshly absent before/after the unchanged
protected/Z/argv/cwd/FD/maps/deleted-reference/stdin checks across700 scopes.
All888 original names are absent with original parent lineage;1,692 unique raw
lock/control paths match complete metadata/default attributes and hashes.
All888 current raw manifest/witness bindings and byte-custody seals are checked
against preserved image identity without reopening original payloads. All19
archives, totaling62,724,320 bytes, match the compressed hashes and metadata
bound to their completed independent restore/CRC proofs. Every original FD closed
before final guard and no helper uncertainty occurred. Source6b77/1,270 inputs
and13 actual tools matched before/after. Gate/stage/SQL authority remains false.
Actual observer outer receipt SHA256
`f8b83be7d4f74e5e7af25ff84cf25e95abb5add1dba6248ac2427aa3edd6eb4a`
records the real terminal result. Current Home4,344,705,024 bytes remains below
the full-gate plan. No source application or NFS operation ran.

The second artifact protocol remains source-only: exactly531 additional
metadata-potential images, with actual G1–G4/STG001 source-version profiles kept
separate from current6b77. Its disabled proof placeholder is being replaced only
now that the actual5918 full current proof exists. Root/peer source review,
current-file capture, independent custody and exact action review remain required
before any mutation. The optional2GiB capacity question remains pending; it does
not authorize host changes or unrelated cleanup. A receipt-only look at generated
Python cache candidates found only48,754,688 allocated bytes with corresponding
retained source files; no cache cleanup was authorized or executed. The original
four environment locks remain raw. Stage3 continues with only STG-002 selected.

### Additional531 source reviewed; first capture held before original access

Root source review537c6051 and peer review
`d28aa2467a456c3e80a93927a1e843b895b23c992e8fe49fdc4f6057bbb02ca4`
passed the new five-profile protocol:531 exact metadata candidates, distinct
actual producer versions, current5918-based5,001-identity/full-scope guard,
explicit unsealed-copy role and byte-identical restore/CRC archive core. Root
authorized current-file capture only, review SHA256
`23c7c1cc08c7cc32bf251f9d5298af20c3fed182820e0afb1f3034183ec98489`:

```sh
rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/additional-image-preservation-v1/prepare.py --script-sha256 2ce9dbc7d148c1dc0a9f1fb1cbf400b14d3a9a85ca829cf8caa75eab01f21451
```

Actual tool chunk542f2e exited1 at the initial stopped-before guard:
`/proc/3918550/cwd` denied inspection and the exact approved-process check held.
This occurred before any original interlock/payload/control opening loop. No
manifest, results or summary was created; no archive, unlink, SQL, application or
NFS action ran. Failure receipt SHA256
`0affea2962c46df8e19b4b3d18742cf27c77319cc36f7d9f29ce305192195a8d`
and initial process inspectionac93c9ee are retained. The failed attempt is not
reclassified as stopped work or successful capture.

Read-only process/logind/system-manager evidence identifies a live SSH mediator,
PID3918550/start95592209, UID/GID1000, single thread, session70. Its root-owned
parent3918546 is the logind SSH-session leader and descends from the system SSH
daemon. Exact identity record2cc695bb and independent provenance/argv receipts
support source review of this specific host process; they do not prove executor
drain or authorize a general SSH exemption. All six existing configured protected
records, the single historical zombie qualification,5,001 actual-birth absence
checks,700 inherited scopes/five p1 restrictions and ordinary child/worker scans
must remain intact. A new reviewed adapter is being prepared with fresh trusted
identity checks before/after; no original guard or host security state has been
changed. Original531 source/reviews/failure remain frozen pending exact adapter
and integration review before a new serial attempt. Full Gate5 remains pending.

### Exact SSH session guard source review; STG-002 remains unaccepted

The additional531 first-capture attempt remains preserved as actual chunk542f2e,
exit1, before original interlock/payload/control reads. The exact new live SSH
mediator3918550/start95592209 is independently qualified by its full typed identity,
root parent3918546/start95592194, system sshd1250/start699 and fixed logind/session
scope provenance. Its live state is not stopped/drained executor evidence. No host
security, process, mount or NAS change was made.

A separate immutable source-only adapter was prepared under
`.scratch/stg-002/session70-guard-adapter-v1/`: adapter5233f6f5a18ca81b,
body2d78733e775b7e87, source pins5434be98. Root reviewac0b241c3b87eb5e and peer
review410e37b4a8c5c453 pass. The inherited fresh guard body is byte-identical after
removing its one exact typed identity append immediately before unchanged stopped
checking; the bootstrap is byte-identical to the reviewed13-definition bootstrap.
All6 prior identity records, ordinary descendant scans, old historical zombie rule,
all700 inherited restrictions plus the same5 action roots (701 unique) remain.
Trusted target/parent/service/logind/argv observations surround the cloned guard;
PID reuse or provenance drift holds. Corrected provenancec849883910dcd226 changes
only a mislabeled source-SHA prefix, preserving originala369 receipt.

These are source reviews, not runtime acceptance. The concrete integration must
preserve the caller's unchanged5001 actual-birth absence loop before invoking the
pinned adapter. Root and peer must review its full dependent changes/capsule before
any capture retry. Frozen531 source and first-failure evidence are still unchanged.
The strict Gate5 remains unlaunched; Home4332232704 and Root472424448 available
bytes at this checkpoint do not meet the unchanged Home5905580032 planning floor.
No later task or actual NFS/provider acceptance follows. Optional additional space
has not been supplied or authorized by a user reply.

### Additional531 exact-session capture retry passed; custody/action pending

Root applied only the reviewed source candidates after preserving all13 initial
source/review/failure files in `first-frozen-before-session70`, capsule12dceeb4aabb15d5.
Integration receipt ea206938baac997a records Root review4e4937b5521c1117 and peer
reviewc0fff51aa2519595. No product source changed; all1270 source rows were rehashed
unchanged at6b77da4d before integration. The original5001 actual-birth absence loop
remains before the exact-session adapter, with all prior records and scopes retained.

After every agent tool/FD hold, Root executed exactly:
`rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/additional-image-preservation-v1/prepare.py --script-sha256 47cc32567bf069149bb0dbd1b808dc20eb8152b06a5c5a77b25eaa82cee84ae8`.
Actual82222 joined exit0. Manifest163ac6b793d28e8eac3941372cbf98455c0a35e6850d4861d86cbc959c86a9a8
is24095445 bytes:531 rows/12 batches/555384832 logical and allocated bytes,0 skipped,
347 sealed/179 derived/5 explicitly unsealed owned native-copy byte artifacts.
Actual outer receipt066bd02e6cd6bf275a3ab22ae18389c1658ed5fbcab349402934e3795865408d
pins preparation source, real join and Root reviewd3881cf8feb6881b. The first failed
capture/frozen inputs remain retained. A saved-JSON inspection first assumed a
nonexistent top-level rows key and exited1 before writing its outer receipt; the
corrected reader used batch rows. That inspection did not reopen any original.

Both fresh guards rechecked all5001 actual birth identities absent and all700
inherited restrictions plus the same5 action roots (701 unique). Exact live SSH
mediator, trusted root parent/system sshd/logind and controlled argv provenance
passed before and after each cloned guard; it never became stopped-owner evidence.
All50 manifest source-identity inputs include the exact adapter and dependencies.
This is current byte custody capture, without SQL/historical phase authority,
archive/unlink, NFS/provider or gate acceptance. No free-space gain is claimed.
The NEW independent custody verifier must bind the actual manifest/summary/outer
and pass Root/peer source review and actual readonly validation before a separately
reviewed bounded preservation runner. Home4303675392/Root472424448 still do not
meet the unchanged full-run planning floor. STG-002 remains in_progress/unaccepted.

### Actual531 custody and909 metadata pass; partial6 action run held

Independent readonly531 custody verifierf9a9d4c348aa7dc8 passed Root source
review0b07842dd0b52668 and peer1394bdbdf75ef190; runtime admission1a4e06d4b39fca12
followed all-agent tool/FD closure. Exact invocation was:
`rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/additional-image-custody-session70-v1/verify_current1.py --script-sha256 f9a9d4c348aa7dc8820665155e9897e00df9c85ec5e9194a36d40f08c960fe8f --manifest-sha256 163ac6b793d28e8eac3941372cbf98455c0a35e6850d4861d86cbc959c86a9a8 --common-sha256 f85ecd13cf9a8b435a90a10091181e74efdb3a20a165e4a9e7b789e9c1846440 --expected-rows 531 --output-leaf current-custody-review1.json`.
Actual78938 joined0, report4225eca7f5827b67c4e3f99e25d478f1ded5b6cc888d0a5c500a088b6b232de0,
outer34ef70668834c3fc90f483ff984690cc461fd0084f4272c18171b6e3b7e33cd7.
All4757 entries (531 payload/2817 lock/1409 control) and all531 artifact bindings
passed; all originalFDs closed before final5001/701 guard, failures/uncertainties0.

Before any preservation action, Root33b52410f19f312b and peer86355ef56550f31a
reviewed the separate fixed909 private source.sqlite metadata role. Nineteen
metadata helpers/bounds remain AST-identical; actual5 executed source profiles and
creator function bind exact sibling paths; native/original/recovery/coupledWAL
remain excluded. Invocation:
`rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/private-replica-inventory-prep-v1/list_metadata.py --script-sha256 4cda3aca72511ca162ff48c4a321b882f6ebfbdc1d6ce62172e749f5bf962fa1 --inputs-sha256 6caab773a067b971bf83a8b4c88de29b0204a34f258f192aab5a925f4339f41e --review-sha256 5ca98e356337f0a6b6b01fa30c21468ace54ac0a6e8b095c7f6aacf4b18fb880 --output-leaf inventory1.json`.
Actual37080 joined0, inventory1d8237cefafc45cf5c4739bfb89e031e0b18e5a1b3ac67a53c6b8608084af224,
outerc2ef75d3492b348cbea4d502693dcd4c1cb5ed3884d85672be0011781eb11c17.
909 rows/5544 facts/121638 stats/159 rawcontrol groups, aliases/partial/FD uncertainty0.
847 present917868544 allocated bytes;759 metadata-potential827494400 upper bytes.
This is metadata only: no original image content/SHA/SQL/seal/cleanup/freegain.
The531 protocol exclusions remain unchanged. The first Root saved-graph inspection
used an incorrect candidate_count field; actual plans909 was then checked correctly,
with no original access or source changes.

The new12-batch runner4c70b20b4500a711 passed source peer reviewc28fb3ad8e225e0e;
Root exact action review2f4d411fcb39ae76 pinned163 manifest,4225 custody and34ef
actual outer. Serial loop,20ms monitor, pin/authority/capacity mechanics are
byte-identical to the prior accepted19-batch tooling. Source inspection initially
selected the wrong AST loop and assumed results absent; actual batch loop is
byte-identical and preparation creates an empty owned0700 results directory.
Both holds occurred before action admission and affected no original files.
Command:
`rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/additional-image-capacity-actions1/run.py --review-sha256 2f4d411fcb39ae76524b8fb0ffd63bd153c350056669715fe238327518412c2f`.
Actual72638 joined EXIT1, not complete success. Indices0–5 each actualchildexit0,
full independent restore/defaultattrs/metadata/SHA and gzipCRC before exact unlink,
resultPASS, survivors0 and postjoincheck failures0. Index5's global process snapshot
monitor raised `ProcessLookupError: [Errno 3] No such process`; the runner correctly
stopped before index6. Its failed state/error17441cd451ebdb6a and all logs/joins stay
immutable; the unknown sampling PID/stage is not retroactively classified benign.

Partial outer05c41403efbae412597c1613ce7e179977164f538b79ca27eac593e4b8d41ce7
records six completed batches/288 payloads/294584320 logical bytes and147 distinct
new observed birth identities including runner3928606/start95985593 and outer
3928604/start95985591. Original paths/inodes/ctime for these288 are historical;
bytes/metadata remain in verified PAX/gzip. All rawcontrols/locks/manifests/proposals/
WAL/SHM/credentials/outcomes remain raw. Indices6–11 (243 payloads) were not launched.
Never replay0–5 or rewrite the frozen531 manifest/source50/old runner/failure.
Home4534149120/Root472424448 still fail the unchanged whole-run planning reserve.

Next: separately reviewed fresh PARTIAL postouter/remaining243 current-custody
observer must first check all5148 known actualbirths absent and the full inherited
physical scope set plus exact new output/continuation roots, then verify six archive
outcomes/288 absences/rawcontrols and remaining243 original hashes/metadata/bindings,
with allFDs closed before finalguard. The original exact701 SSH adapter remains
immutable; a separate source-only adapter may tighten its scope set without adding
host exemptions. Diagnose future snapshot ESRCH with explicit fresh disappearance
proof; never ignore errors generically or waive the failed historical monitor.
Only a new remaining-only admission may follow those checks. No gate, stage,
provider/NFS, production, publication or deployment acceptance is inferred. STG-002
is still in_progress, and STG-003–008 remain unstarted.

Partial-observer source preparation correction: the first proposed four new scope
restrictions omitted the already completed readonly custody and metadata runtime
script/output roots. Root added both exact owned roots before new adapter freeze,
preserving all701 prior roots plus DATA/action/newPOST/futureCONT for707 distinct
restrictions if deduplicated as expected. This strengthens coverage; no new host
exception or removed restriction is authorized. The705 proposal remains historical
source preparation, not an actual closure proof. No runtime707 proof exists yet.

### Fresh partial6 preservation and remaining243 current custody passed

The new exact-scope adapter23c063706e7721dd preserves the original5233 helpers,
PINS and2d78 freshguard body/trusted SSH checks. Only the exact additional six owned
script/output restrictions strengthen701 to707. Root cff2239a6370ea62 and peer
4b7b8fd97d5d5382 source reviews passed; all5148 actual known births must be proven
absent by the caller before its import/call. Original partial72638 remains exit1
and retains batch5's unclassified past ESRCH exactly.

Combined observera526ef73126e362f passed Root source review96107c64410925af and peer
8586d8c0b5024290. Root created the exact physical byte-identical external source
`.scratch/stg-002/external-invocations-v1/partial6-a526ef73.py`, with exclusive0600
single-link ownership, outside every707 prefix. Canonical BASE constants and all
scope restrictions stay unchanged; no parent/UID/session exception was added.
After all agents' actual tool/FD closure, the exact invocation was:
`rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/external-invocations-v1/partial6-a526ef73.py --script-sha256 a526ef73126e362fa8072bc8da5c23910a6767aba1e4aa8d41a7503c1139d9f4 --output-leaf verification1.json`.

The first runtime-receipt writer (actual chunkce197a exit1) failed converting its
relative entrypoint to a path relative to an absolute cwd, before any receipt
write. The sequential tool script then launched the same already source/peer
reviewed readonly verifier despite that metadata-helper failure. Root observed the
actual handle48859 through terminal0, with no restart or signal. Postterminal
runtime receipt3cce08724b7a66d0 records both events honestly; it is not a backdated
prelaunch admission artifact. Existing source/peer reviews, exact invocation review
and all-agent tool/FD holds preceded launch. Future dependent launches must inspect
the preceding helper's actual exit before continuing.

Actual48859 joined0. Verification60972a65a9da20caea29c9b84a1a5265e09cf19c0f56bbe0d404530ff64358ab,
outeraa08b985ed6da4bb46af3a3a6dd6b0a8d3bb189571bfba2bf93df68cb5e7b975,
records all5148 actual known birth identities absent before and after, all707 full
physical restrictions and exact live-mediator provenance. Six current archive PAX
streams/metadata/payload hashes/gzipCRC passed;288 original payload names are absent,
539 unique raw control paths/bindings remain current. The independent remaining243
custody passed260800512 bytes:163 sealed/78 derived/2 explicit native-copy images,
1275 locks and649 controls. No completed original was reopened. Every original and
archive FD closed before the final guard, with no helper/FD uncertainty. Current
source6b77/1270 and all13 actual tools passed before and after. No original mutation,
SQL, app/lock changes, restore/init, signal, cleanup, NFS or host-security change ran.

This proves current partial preservation and remaining-original custody; it never
changes the historical12-runner exit1 into success or authorizes continuation.
Prepare a NEW runner admitting only6–11 against actual60972/aa08 and a strictly
reviewed future snapshot monitor. A future ESRCH may be treated as discovery-entry
disappearance only after two fresh BOTH PID-directory and stat ENOENT observations,
with PID/stage/errno recorded and known births retained; lingering/reused/denied or
otherwise uncertain processes hold. Source helper tests are separate from required
actual process/NFS evidence. Keep the original531 manifest/source50/core and all
failed evidence byte-frozen. Actual measurement Home4523048960/Root472424448 remains
below unchanged full-run planning reserve. Gate5 is still unlaunched, STG-002
unaccepted and later packages unstarted.

### Remaining-only continuation passed; whole12 fresh closure pending

The initial continuation freezee72569a5 had a real source-review blocker: inherited
write_new streamed JSON without enforcing its promised16MiB ceiling before writes.
Peer held approval before any remaining action. Provider preserved that exact
freeze/pins/docs/diff in preimage capsule d8c5f0bb, then changed only write_new and
added a cumulative bounded writer. Every raw write, short-write remainder and final
newline must fit16MiB; overflow/IO uncertainty preserves the exclusive partial file
and holds, with no truncation-success or full-known-closure claim. Eleven small
owned writer fixtures passed (390 bytes, receipte6a32db93060f8c4). Initial F401 on an
unused test import was retained and corrected; tested preimage remains preserved.

Strict monitor helper980f7aab passed18 pure-injection cases, receiptade8fc9421c3bb21.
The first synthetic attempt caught double-logging of a hold; its source/test/failure
were retained, and SnapshotHeld passthrough fixed it. Future ENOENT/ESRCH discovery
entries require two fresh BOTH PID-directory and stat ENOENT facts, logging PID/
stage/errno/known starts while retaining known records. Present/reused/denied or
otherwise uncertain cases hold. These are local helper checks, not NFS evidence or
a retroactive classification of historical batch5's unclassified monitor failure.

Corrected continuation991e242b7f073ae8 passed Root source reviewb4b1ba4607766cbc and
peer5175bb3a764cb4c3. Root created canonical CONT/run.py and an exclusive physical
byte-identical external entry outside707, retaining all BASE values/restrictions.
All other agents were authoritatively completed with their last tool/FD closure.
Concrete remaining-only admissionac158f01d55e9f28 bound actual60972/aa08 and exact
6–11/243 payloads260800512 bytes, original source50/core11cd and the tested helper.
Root checked the metadata writer's actual exit0 before invoking the dependent run.
Exact command:
`rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/external-invocations-v1/continuation-991e242b.py --review-sha256 ac158f01d55e9f288105668476c955a6563c4cef66468427b4cb29d3fc2f9365`.

Actual35262 joined0. Each remaining index6–11 actualchildexit0/full independent
restore/defaultattrs/metadata/SHA+gzipCRC/PASS, with monitor errors0, survivors0 and
postjoin drift/guard failures0. Before each child log opens, all5148 historical
known births and prior completed child samples are freshly absent, then the full707
guard passes; after actual child+monitor joins and log closure, the same proof runs.
Only exact remaining original payload names were unlinked;0–5 were never replayed.
All raw controls/interlocks/manifests/proposals/WAL/SHM/credentials/outcomes remain raw.
Original inode/ctime for all531 payloads are now historical, and complete bytes and
metadata remain in independently verified PAX/gzip.

Actual outerf517e6c7c82ea00b19bdbf3f9d508bf8b4f4e65883d11fba107ca16e22254996,
result21a8dcae72e7026b80e7dff0b9020ea63168a916d44b6959f3293e8a032fd2a2,
processes7eea86a4f5ba93cd711eb2237b7b6ad48dc4ae0094265a53110325b281d17383
bind runner3939417/start96398575 and outer3939416/start96398573.99 distinct new
sampled births include those two.113 discovery-disappearance events each contain
two actual directory/stat ENOENT observations and preserve known records; they are
not graceful-owner or uncaptured-birth completion receipts. All full child/event/
guard evidence is bounded and SHA-referenced by the aggregate, which retains every
known sampled PID/start. The new run status is
ALL6_REMAINING_JOINED_PASS_ORIGINAL12_FAILURE_PRESERVED. Initial72638 remains
TERMINAL1_MONITOR_HOLD_PERMANENTLY_PRESERVED, never all12-runner success.

Home4723154944/Root472424448 still do not meet unchanged5.5GiB planning reserve.
Before private759 capture or a gate, require the NEW whole12 fresh postouter proof:
all5148+99=5247 actual known births absent before23c and again after allFDs close,
full707 scopes, all531 original absences/rawbindings and12 current archives with
stream metadata/SHA/gzipCRC; source1270 and13tools before/after. Source-only disabled
all12 observer/private759 protocols remain preparation, not runtime acceptance.
No SQL/phase/restore-authority, actual NFS/provider, gate or stage acceptance follows.

### Whole12 preservation and full postcontinuation closure passed

The first all12 observer69bba1c2 was held in source review before invocation: its
common saved_batch check expected an intent.manifest_sha256 field which the actual
remaining-only991e format does not carry. Complete source/docs/pins were preserved
in capsuled07ae36ac2394310. Corrected6fa043d604d8fe16 changes only that phase-specific
check: old0–5 require the actual manifest field; new6–11 require exact admission
ac158, their exact fixed command carrying163 manifest and the existing full
external-guard checks. Execution receipts were never changed. All12 saved-receipt
preflight33feb56b7b21ab0f passed all531 durable intents and actual schemas. Other
functions remain byte-identical to the held source. Static checks passed.

Root all12 source/external-entry reviewbc74036fd49c44c5 and peera6e477689c8575ee
rehashed712 merged source/evidence pins and the original50 capture sources. Root
created an exclusive byte-identical physical external entry outside every707 prefix,
retaining the canonical BASE and every restriction. Runtime review794c2ad2d3aa2fff
followed actual agent tool/FD closure. Its actual exit0 was checked before launch.
Command:
`rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/external-invocations-v1/all12-6fa043d6.py --script-sha256 6fa043d604d8fe168d131171311c19714a900f5a7146abddf88561e816b0a172 --output-leaf verification2.json`.

Actual92708 joined0. Verificationf92d829f9c361fce795356e79f36076a9d33215cabe2b6de24d225a590f87afe,
outerc0be1114ed7965cf9ad5f8a70030e0e811446ccb3b4cceb4bf005aeb679ab50d
prove all5247 known actual birth identities absent before and after, full707
physical scopes and exact-mediator provenance. All531 original payload names are
absent;12 current compressed archives passed metadata/full PAX payload SHA/gzipCRC;
966 unique raw control paths/bindings remain current.113 actual monitor events each
retain two fresh directory AND stat ENOENT observations and never infer graceful
owner completion or delete known records. Every original/archive FD closed before
final5247/707 observations, with no uncertainty. Source6b77/1270 and all13 tools
passed before and after. Current report is2532128 bytes, under unchanged16MiB.

This is PASS_ALL531_PRESERVED_AND_FRESH_POST_CONTINUATION_CLOSURE. It permanently
retains original72638 exit1; completed0–5 were not replayed. No SQL/restore phase,
archive initialization, production/NFS/provider, full-gate or stage acceptance is
inferred. Home4715556864/Root472424448 remain below the unchanged full-run planning
reserve. The next source-only private-copy protocol may use actualf92d/c0be and
all5247/707 current guards; its759 metadata candidates still lack current byte
custody/seals until separately reviewed actual capture. No earlier5148 fallback or
blanket source.sqlite/native/coupled/recovery exemption is permitted. STG-002 remains
in_progress/unaccepted and STG-003–008 unstarted.

### Exact private759 current-byte capture passed; custody/action pending

The new private-copy role is restricted to759 metadata-positive1d paths/profile/
creator mappings (171 per G1–4 and75 STG001), not a basename exception. Native
qualified() and the archive/restore/CRC core remain unchanged. Coupled private
sidecars/native originals/recovery/publication paths remain excluded; original
nativeowner/WAL0/SHM and all12 controls/interlocks must match, private WAL/SHM/journal
must be observed absent, and no SQL validity or historical phase is inferred.

Sourcecommon6b14dfc31a9fc7c3, prepare3996682dd65985f7, compactc09310caf7d13847,
currentguard071bac0ccfb7b61a and sourceinput432490536deb8253 passed Root review
14b168f93bc92ddf6 and peerccdc177b4c5d8fb2. The guard sourceinputs a6d46fc231f8aa1d
bind actualf92d/c0be/92708 and independently reconstruct609prior5148 plus actual
35262sampled99/runner/outer into all5247 original birth identities. Fresh absence
precedes the exact23c707 adapter, without an old5148 or oldguard fallback. All43
helper/proof/source/identity/provenance/review dependencies enter admitted capture
source_identity before any original access. Root capture review6d17eeae6e1394ef
and all actual agent tool/FD closure preceded the exact command:
`rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/private-image-preservation-v1/prepare.py --script-sha256 3996682dd65985f7392bf5c4d61b64fdeaf5e400e52eea57565631d406d7a3a4`.

Actual36224 joined0:759 rows/16 batches/827494400 logical and allocated bytes,
0 skipped. Manifest87d3610dda47f4a09bda557f52a6167fbfe9a32dfd3ba8bb70602c1b79b9c5d0
is41190163 bytes, under unchanged64MiB. Prepared summary50033fd6f26d375f586b50df043d6f181e83025eb00ce7b3c147d4b0686433fe;
actual outerf59a7c7f5ae398823d0665f0eebe92dd0034e71e33067a08b9d281d875114688
binds84 admitted source identities and real36224/0. All5247/707 current process
checks passed before and after closed original descriptors. No SQL/app, archive
write/unlink/init, NFS/mount, production or host-security operation ran.

This is current owned test-byte capture only, without cleanup/freegain or gate
acceptance. Home4668383232/Root472424448 at checkpoint still fail the unchanged
full-run planning reserve. A NEW independent759 original/payload/control/interlock
custody verifier must bind actual87d/f59a/5003/36224 and pass Root/peer review then
actual readonly validation; a separate16-batch Root action admission follows only
after that proof. Source-only disabled action preparation is not approval. All old
531/source50/failed runs/PAX/current5247proofs stay immutable. STG-002 remains
unaccepted and downstream tasks unstarted.

### Private759 independent current custody passed; bounded actions pending

Actual-capture-bound verifier10254784892525e1 passed Root review
f42a9e9dcdf0c8b3 and peer5db4ea4ae7198eb7. All84 admitted source identities and
actual87d/f59a/5003/36224 fields were checked. The full payload/control/interlock
hash/metadata/lineage/defaultattrs/newseal/absence/FD-uncertainty logic remains;
only private-copy creator provenance and actual5247/707 constraints adapt the
older artifact verifier.64MiB manifest and16MiB source/report ceilings are unchanged.
A source-only metadata review helper first held on a brittle AST string assertion
for the unchanged64MiB expression (627bfa); its attempt is retained and no source or
original changed. Corrected source checks and Ruff passed.

Root runtime review7fad3f003ae34d4a and actual all-agent tool/FD closure preceded:
`rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/private-image-custody-v1/verify_current1.py --script-sha256 10254784892525e1739ee303b0d810c208b1a396b409d2e9c71722a54c9a3664 --manifest-sha256 87d3610dda47f4a09bda557f52a6167fbfe9a32dfd3ba8bb70602c1b79b9c5d0 --common-sha256 6b14dfc31a9fc7c3c6005f85b13a17c59e92acf3d0e34e46098b09a64a60c705 --expected-rows 759 --output-leaf current-custody-review1.json`.
Actual42053 joined0: PASS_CURRENT_PRIVATE_SOURCE_BYTE_CUSTODY, failures0.
Verificatione836b8f6bc756b2f09e29a4777ed29286af2bddb36c42b224b545d36f58577b9;
outer39679688fbfcf0a017a0dac9b412f681962c2631458c7e5255555cee7216490d.
All9038 entries passed:759 private payloads827494400 bytes,6761 original interlocks
and1518 controls. All759 absences/creator bindings/newseals were revalidated; all
returned FDs closed before the final current5247/707 guard, with no helper or FD
uncertainty. No SQL/app, private payload mutation, archive/unlink/init, production,
NFS/mount or host-security operation ran. Current report3711211B fits16MiB.

New16-action template preparation remains source-only until separately reviewed
actual e836/3967/42053 binding and concrete Root admission. Its one source-generation
selfcheck held before output creation because an unnecessary error-message wording
change broke byte-exact serial-loop comparison (2147ca); the change was removed,
attempt retained, static checks passed. Runtime BASE may be a new subdirectory of
already covered CONT, with external invocation outside707 and no new exception.
Native/coupled/original/recovery exclusions, all raw controls and existing failed
histories remain. Home4665733120/Root472424448 still fail full-run planning reserve.
No gain, full gate or stage acceptance follows from current custody alone.

### First private16 action attempt held before original access

Private16 sourcec9480133 was held in source review before invocation because it
inherited the older continuation's nonempty000–005-results precondition. Root and
peer required a new empty private output directory. Capsuleac5875ad5ecfc3c2 preserves
the held freeze/pins/docs/diff. Correctedc707d6c3a2bce44b changes only the descriptor-
bounded owned0700 EMPTY check; all other functions/serial loop/18-tested monitor and
11-tested bounded writer remain byte-identical. Actual source-owned results metadata
and empty/nonempty/symlink predicate checks passed3426fd8c613b0eb4. No existing output
or original fixture was changed by preparation.

Root reviewb2b1eab3bc06fc1f and peer9b884ba48d28cba7 passed; Root created an exclusive
byte-identical physical external executable outside all707, retaining BASE under
CONT/private759-actions. Concrete16-action approvalc7cd359a5f3320dd froze actual
759/16/827494400,e836/3967/42053, currentF92/C0 andsource84/corec093. All actual
agent tool/FD holds preceded:
`rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/external-invocations-v1/private16-c707d6c3.py --review-sha256 c7cd359a5f3320ddff88ae1ee5f008f21db8362eb359e2f6d7b55095fb859405`.

Actual96733 joined EXIT1. Index0 child actually exited1 during archive_batch's
initial c.fresh_stop, before original/control/interlock FD opening, output creation,
archive or unlink. The unchanged current707 descriptor scan correctly found the
controller's live CONT/run/000.log file descriptor held by the parent and inherited
as child stdout. Moving only the executable outside707 had left live evidence under
a historical guarded prefix. The controller did not launch indices1–15. Private
results remains empty; all759 original payloads and original controls remain intact.
Monitor errors/survivors0; missing result.json is truthful because no archive ran.

Failed outer4e07c2f261b3ea3089f58e61141d56b49f53d90d9f7922e464a7ed1d11b6f043
retains source, exact child log/join/returned1 and runner-error evidence. Seven new
known sampled births include runner3947637/start96682196 and outer3947636/start
96682193. Current read-only custody e836 is not rewritten or reclassified; the
failed action never reached an original FD. Home4657995776/Root472420352 remains
below whole-gate reserve. Original initial531 monitor failure also stays retained.

Next is source-only NEW retry with the entire owned BASE/RUN/script/live logs outside
EVERY unchanged707 prefix, not a descriptor/parent exception or scope removal.
Private manifest87d/source84/common6b14/compactc093/currentguard071 stay byte-frozen.
Bind failed7 records plus5247 predecessor into disjoint5254 fresh absence observations
before each707 check and all subsequently joined retry samples. Recheck current
original custody under existing original interlocks before mutation. Root/peer must
review exact new source, failed-boundary evidence, external physical/argv/log
locations and a new concrete admission before any retry. No actual retry, cleanup,
SQL/phase/restore authority, NFS/provider, full gate or stage acceptance follows.


Current status checkpoint (2026-11-15, user requested update while work continues): STG-001 remains accepted at0336a90; STG-002 implementation and human contracts are integrated on frozen6b77 but unaccepted. Private759 capture36224 and independent custody42053 joined0. First private16 action96733 joined1 before original payload/control FD opening because its own live log was inside the unchanged707 guarded scope; all759 originals and empty results remain preserved. New retryda753 moves its entire runtime/evidence tree outside707 and includes the failed attempt's7 identities in5254 prior fresh checks. Root physical/source review passed; independent review/action admission pending, no retry has run at this checkpoint. Complete strict web/build gate, STG003–008 and actual two-export NFS validation remain outstanding; shares/production untouched. Full goal remains active, no acceptance inferred. Saved evidence and updated interruption handoff: `.scratch/stg-002/current-handoff.json` and `private-image-capacity-actions-retry1/`.


Private16 corrected retry (2026-11-15): Root action approval7e1dfda8 bound frozen runnerda753, peer66dff588 and physical19-path qualification outside707. Actual `rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/private-image-capacity-actions-retry1/run.py --review-sha256 7e1dfda83e39bc7acba0466723a549734fa179ccecf31112030ca2749995d23a` tool84828 joined0. All16indices0–15 child0/PASS/full restore and raw-byte checks, no monitor errors/survivors/post-join failures. Outer163b8448f191e488702e2adfa7b063a61bac9f4bb46edd58159e3f7530b8eb43; resultf73059a5392abbe2474074feca85d9726c272971e9791466500546e256b0eb92; owner0859a3d89813954c10367bf708d8c1b5721d670661d024780d2188ac66a62aa0. 282sampled+2runner/outer=284new records,315 strictly classified disappearance events. Prior failed96733 is permanently retained. Independent fresh5538/707 final observer remains required; no current closure inferred from wait0. Home5301874688B/Root472412160B: Home remains603705344B below planned5905580032, and66734432B below launcher5368709120. No full-gate/task/stage acceptance. Two current-task generated worktree environments are under source-only provenance investigation; no environment walk/cleanup authorized by that preparation.


Private759 final closure (2026-11-15): first readonly observer56ef actual47307 joined1, report508658283aae29d2f2f52217c3474bbf3f9736e5c6d47a6921ed84d56c596226. All5538 prechecks/full707 guard passed; omitted TOOLS pin caused KeyError before `verify_completed`/original raw/archive FD phase. Failure/source retained. Source-only dependency audit found one further unbound TOOL_INPUT receipt; both current hashes match immutable historical observere754 PINS. Prepared siblingv2 was never run. Siblingv3 changes only2input globals; all19function/class bodies unchanged. Root7d392804 and peer7d2e6f50 reviewed905actual/996mergedpins. Actual `rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/private-image-post-review-v1/verify_private16_v3.py --script-sha256 4ebc0d922476a01744b711870768fea1ec0b746c0ea4f918b338738da620f91b --output-leaf private-verification2.json` tool89360 joined0. Proof3cd66087e87e3257ca0d665b2bf9963e9ebd60b320d45b3ee96f82ad4e0bc8c8 and actualouter6a820457ea19d1c1bf9541941a854b0a7415972505f3c81139e9f4db1715977e establish all5538 known births absent before/after707scopes,759original absences/16current archive SHA+CRC/1523unique rawcontrols, source84/current6b77/1270inputs+13tools beforeafter and alloriginalFD0/no uncertainty. Historical original inode/ctime/phase remains historical, no SQLrestore authority. Home5292855296B remains612724736B below planned5905580032; launcher5368709120 and Root402653184 floors unchanged. No gate/task/stage acceptance. Next authorized work is bounded metadata-only inspection of precisely two current-task generated worktree `.venv` roots; source laneowners/HEAD0336 established, creatorargv flags unavailable, reclaimable bytes unmeasured. No cleanup or other environment follows from that inspection.


Generated-environment capacity qualification (2026-11-15): actual nofollow/O_NOATIME metadata command41deb5 joined0 for exactly currenttask api/authority `.venv` roots. Inventorycd10c58c460de20405711d15f28ba2423e2fa33c6046642ec0add5d37768f9c0; outer234236285dbec059e2a1977dc1e9add6446244afcc295a9e6075925a260e9670; sourceecda0aeb5ef5b534f18335c7b93db87b6c39babbaaf57dff07db8aa1db39c39e. 10578unique singlelink regular inodes/333709312B allocatedupper, pyc29736960B;16filename-held unknowns622592B,2rawlocks0,8symlinks retained. No contents read or cleanup. These two alone cannotfillthegap. Saved four-STG001-env metadataf60b4789886b85b10541b4ca305c46adb39b51ae6af7937f1645077c32831ba1 reports315281408B regularupper. ReadSurface1c2f0194 finds FS19 permits disposal of exactly attributed generateddependency inputs while preserving firstparty/license/provenance/executionevidence; savedmetadataalone doesnotprove RECORD mapping/bodyownership. Historicalprofiles differ; no0336-onlyrebuildclaim. All-text-entrypoint retention leaves491188224B broadsite-payloadupper; two exactwheel-native Ruff/Pyrefly binaries113377280B may bequalified separately, not blanketbin deletion. Next authorized readonlyqualification covers precisely6env RECORD/packageheaders+mapped-bodyhashes under2GiB cap, no SQL/import/proc/mutation. Provider prepares separately reviewed709restriction caller retaining immutable707/body/SSH/5538rules. No cleanup, gateacceptance or capacity gain inferred.

Installed-host boundary recheck used only `rtk proxy hostname` and `rtk proxy findmnt /srv/hfcache`: actualhfcachewriter.lab.cross.solutions; liveproduction NFS4 nas.lab.cross.solutions:/mnt/tank/huggingface-archive with hard/nosuid/nodev/noexec. No archivecontent access/mutation or host/NAS/mount/security changes. This production binding is never a fixture or proof of either supplied test export.


Capacity correction and acceptance hold (2026-11-15): six-environment qualification actual session41059/terminal9c865a joined0; source6e5434ee, manifest957fb1fe3b40f5ad386e00c818213de877c86bc21d921fb891efc8908b6a514c and outerb0bb452016eeef2c8d25859a8915eccb8c75fae1d889a29f6649188a2eb8ec09. It attributed17667 RECORD-hash files+3306 sourcebuddy caches, with zero errors,519218439 read bytes and all original FDs closed. Allocated bytes remain upper bounds, never freed-space evidence. Root actual `rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/generated-env-guard-v1/guard.py --script-sha256 090581c4f03d88e5808a7794606404635b404eadbd17bd2c84ffe2f88f4e1c6c --output-leaf guard-verification1.json` session22847 joined0: proof47819317cd7d0a8124fdc161f0656e4baee1f1cc4b05f016c09f168e1c01ab35/outer8791f6bd6c5fa4dd173f7d8d94d701adcad879c9c50d3c620f21179e7713aa17 proves fresh5538 identities before/after exact709 restrictions with the unchanged707/body/SSH checks. No cleanup follows from a process proof.

The finite plan14d13a51 (Root370deb71/peer5c35e1ac) covers20973 dependencies plus3792 preservation rows, including8 mandatory raw overlaps; only3784 archive originals could later be eligible. Source helper3428790ae05a5e5526034d48bdf941f7130879d84a88e2e69e682af99ff2ef3e and eight unrun fault checks are FROZEN PREPARED_UNUSED as e010c8281d4f22779c15cbb854c8a4ad481de93782880165c5014a2adb0fef80. No helper tests/imports/capture/reclaim ran, and no environment files were removed.

Actual `rtk proxy findmnt -T /home/tyler/Projects/hfcache -o TARGET,FSTYPE` reports XFS. Four `rtk proxy xfs_io -r -c 'fiemap -v'` commands on the api/authority Ruff/Pyrefly files show identical shared physical ranges in each pair. Exact commands/outputs/version6.16.0 are retained in `generated-env-reclaim-v1/xfs-physical-capacity1.json`; the absent local Linux header attempt885204 is retained there and upstream kernel definitions are linked. Mapped-data duplication56684544B reduces645689344 allocated upper to at most589004800 physical bytes before archive/control costs; B-tree allocation overhead is conservatively retained. With actual Home5270441984B and unchanged5905580032 planning floor, at least46133248B remains missing even at that optimistic bound. Peer387c152006ef53fc5c0997cd55a4855c85cfa0970efd6f77851fd07fcb46d012 confirms the arithmetic; other sharing can only reduce gain. A bounded completed-gate evidence metadata inventory3f8683ce3300a57c25176dfbc49c15fe3e3f7d5fbab843853df4d4f001c4b58f finds only8 large reports/22282240 allocated bytes; even zero-cost reclamation leaves23851008B short before any output costs. Their contents remain unread/unmodified. Thus environment cleanup and report compression are held; this is a concrete physical-capacity prerequisite, not a test waiver. Full strict gate remains blocked. Source-only preflight of four remaining individual UI/API fixture journeys is independent authorized work; partial results cannot replace the required whole gate.


Independent remaining-functional validation plan: source-only preflightbfcdbecc2ad64670a6e7b1a6cefc378d1b0e4812567cd5dc71214e6ad84d8153 covers the four existing default indexed/job-observation/job-recovery/database scripts, preserving both prefixes and all six database journeys, tool identities82526 and source6b77. No test was executed in this preflight. The proposed individual-command allowance1GiB plus0.5GiB Home reserve is an engineering forecast, not a proven peak; Root384MiB and full-gate5.5GiB/5GiB floors remain unchanged. Every next command requires fresh capacity and actual completion plus full source/process/fixture closure. The first indexed focused driver is being adapted from tested983sourcee41db0a8 using current090709 guard, tested strict980f monitoring and capped da753 writer. Its evidence/observer must remain outside all restricted paths, including preserved short runtimes and new web artifacts. Root and peer source review and concrete runtime admission are pending. No environment capture/reclaim or helper fault test ran; helper342/e010 remains prepared-unused. These focused functional results cannot be combined into a full strict-gate pass.


Focused indexed-launcher first attempt: source3e6760b8/harness80bb1182 passed Root81bf5fc4 and peer30a8d3e2 review; concrete runtime8e44bc61 admitted one whole default indexed command. Actual `rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/later-functional-indexed-v1/launch.py --harness-sha256 80bb11822d29da110233d2db8d42ed4dcf7930e4b0655ebaf9f138646a121c74` session33873 joined1. Its top-level .scratch snapshot reached10000 names before pregGuard/log/Popen/workspace creation. Durable failurecf7a190b1ad4174dd9f8333289ecedf693da3b3a12984a61b2d541e9abb03fc2 retains exact traceback/source/command; no test child ran or indexed pass follows. V2 source-only correction uses the fixture's existing supported `--runtime-parent` at a new short owned private path, preserving the count bound and all test/security settings. New code and runtime require separate source/admission checks.

A separate bounded policy review7150db0b53f2a3ca0ea3176c8ff5c729c7cdc45c2386042e6cdeef3ed1c45e12 distinguishes retired synthetic test fixtures from operational SQL recovery inputs. Exact Gate4 backend13978 passes and exclusive p1 allocation support retirement in principle, but wholeGate4 remains failed. Complete opaque current-byte/defaultmetadata preservation may retain nonempty WAL/SHM/damaged states without claiming valid SQL/phase/recovery authority. Ownership/current membership, alias/mount holds, original-interlock/credential preservation and durable raw-or-artifact locators remain required; no immediate retirement follows. Actual metadata session78611 joined0 with inventorya123194feec445ca610192658812aa2352f63d7369940ead122eb69fe7227146/outerb912cda09c4dfe7528b5140c03d9c81cfee793e6d59c6f5d2703a7d23a8196e4, source8125e08fe4aba321faa6447aba7baefe4f55bc259e776d0d4f4eecd39564334e. Coverage is PARTIAL at150000 names:71162 unique owned regular inodes/1021059072 allocated upper/832970841 logical bytes,71369 directories,6788 symlinks,37 FIFOs and121 sockets. No unknown owner/device holds;158 special types and11 propagated entry-limit holds retained. All directory FDs closed, no body/target/proc/guard/SQL/FIEMAP reads or mutations. No bound raise/restart; saved-metadata-only finite candidate/locator analysis is next. COW and actual gain remain unmeasured. No cleanup/capture/sourcehelper test or stage acceptance is inferred.


Focused indexed validation ran (2026-11-15): correctedV2d09da195/harness1ef36fac passed Root954bed22 and peerb4b2c3ee review; runtimeccd7e1c8 admitted one whole default indexed journey with both prefixes and the fixture-supported private runtime parenti3. Actual `rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/later-functional-indexed-v2/launch.py --harness-sha256 1ef36facfc0f112c6898d861841cdfc5b7a0d23d71c679328d5106fb17cc6455` session79480 joined0, actualfixture child0. Both root and/management profiles passed source/API drain, Caddy-closed and archive-byte-preservation assertions. Caddy source uses terminate/wait with a kill fallback; neither graceful exit nor a specific Caddy returncode is inferred. Source6b77/1270 inputs,13 tools and inherited environment are unchanged. Retained workspace/runtime/build footprint14712832 allocated upper/14552833 logical/691 regular files, no holds or overforecast; Home5232021504B/Root472399872B. Actualouteree39721ff5b3fd2b4aa9680b7ea768224111236a27ff562e99c66be4d1d6fedc binds44sampled+2owners=46new records and23strict disappearance events. Independent fresh prior5538+new46=5584 (if disjoint), exact709+4new restrictions=713 and browser/producer/source/FD closure remain required before any next command. No fullgate/task/stage or installed/production/NFS acceptance follows.


Independent indexed closure completed: frozen observer7993fbd7 passed Rootf0695d06 and peera42e866b reviews; read-only runtime7773d5e5 admitted actual `rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/later-functional-indexed-post-review-v1/verify_post.py --script-sha256 7993fbd7df57ba60c824ddc5cdf66528c80e21e4b64d342fa983bb91eb75a04c --output-leaf verification1.json`. Session72435 joined0. Proof17e532cfa4f6b964a6137871531318cec3d06162f93e8a6d43cdf2ae9481cefa/outer0023d504e5adc581877cf77aa18a43b2cd6cb27fd5f3a6fe00bd6bba07ed29b5 verifies all5584 recorded identities absent before/after713 exact restrictions, unchanged guard body/trusted SSH rules, source6b77/1270 files+13 tools, current runtime-parent marker and14.7MB footprint, both profile browser/source/API/Caddy closure. Caddy graceful exit remains unproven and no exitcode/fallback event is invented. This is focused source acceptance for the whole default indexed journey; no installed/production/NFS/full-gate/task/stage acceptance follows. Home5229060096B/Root472399872B; full gate remains capacity-blocked. Next independent journey is job-observation, source preparation now bound to actual5584/713 closure.


Focused job-observation validation (2026-11-15): frozen launcher889a107a/harness5d1dbbfb passed Root76416617 and peerfb9ec4e6 source review. After capacity probe52290 actually joined0/all FDs closed, runtime3bdf398f admitted one whole default root+/management command. Actual `rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/later-functional-job-observation-v1/launch.py --harness-sha256 5d1dbbfbf38321e0168defd96db8578180395fae396824a2d49d58f03af8b705` session27106 terminal148d45 joined0, actual child0. Source/tools/inherited environment unchanged, monitor errors and postcheck uncertainty0. Outer38a9f6bbe86727b9e4442752eb3bd2d6f11581e308198a2a16348e727bbc2120 binds41sampled+2owners=43new births and21strict discoveryevents/8909B. New restrictions exactly fixed workspace+i4, no invented removed runtime path; footprint7344128 allocated upper/8241390 logical. Home5214793728B/Root472399872B. Independent all5627/715 closure, typed API/worker/SQL/watch/Caddy/browser proofs and separate admission remain required; no next journey, fullgate or task/stage acceptance follows.

Bounded read-only FIEMAP probe on exactly16223 source-qualified owned synthetic backend fixture members actually joined0 (agent52290/chunk3a2a5c), all FDs closed. Report778f0716c46701fcd5f76aa7656c74ea81f1a88fce1d86ddfa4e90c8181a5dc1 and disposition637d378ea5ab39792d5f38bb3a45b688dc22528b367d95b86dcbf9335ca73edd show707502080B unshared mapped data/0shared/0metadata holds at observation. This is neither measured reclaimed space nor sufficient budget: preservation/control costs remain. Original bodies/SQL/capture/unlink were not touched. Minimal existing-protocol subset plus companion generated-environment budget is source-only preparation; no cleanup admitted. Full gate floors remain unchanged; both NFS testexports remain untouched.


Independent job-observation closure passed (2026-11-15): frozen observer85aec68c/pins9d85eac9 passed Root65a62637 and peer56861e66; runtime9cd405c9 admitted read-only actual `rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/later-functional-job-observation-post-review-v1/verify_post.py --script-sha256 85aec68c6edf0dbf0ad4be2acba1f1158b4e82a6e66d29536dc31212540ab26a --output-leaf verification1.json`. Actual13774 terminal3aae1c joined0. Proof27738d0a8e28c469ca9865886a6710264b1826da9ea7deecad85efb158711ddd/outer2d2749bdfa39f2c71deb164a84c6193738239daeba2b19044fe566d1833c99f5 verifies all5627 recorded identities absent before/after715 restrictions, unchangedbody/trustedSSH/PIDreuse, source6b77/1270+13tools beforeafter, current rawi4marker/exactfootprint and bothprefixes typed shutdownack/worker0/API-control-SQLowner stopped/singlePOST/gracefulwatch-API-Caddy0/no-kill/browserlineageabsence. No payload/SQL/app/cleanup/host action occurred; this is wholefocusedsource acceptance, not fullgate/installed/production/NFS/task/stage acceptance. Source-finalization KeyError83478c was corrected against actual3bdf pins{} schema before any newactualsourcewrite; originaldisabledskeleton9ba retained. Latest Home5196640256B/Root472399872B, fullplanned5905580032B gap708939776.

Capacity source checkpoint opaque-reuse-v1/plan1.json.gz ce1b2c59d58269c4f759b9a20fb34d0b836475aa12c1493f720b2271179b9a1a selects553files/12batches,129additive historical locator dispositions and1348retainedrawWAL/SHM. No executable adapter/capture/unlink exists yet. Combinedfixture+env capacity738643968B after344MiB persistence allowance is only an optimistic upper; external envCOW sharing and actual currentfree remain unresolved. Exact bounded metadata-only FIEMAP of24757admissible six-envfiles is authorized next, flags0/noSYNC/nofollow/O_NOATIME/exactMD,4096perfile/262144aggregate/8MiBgzip; no bodies/SQL/proc/guard/app/capture/unlink or security/mount actions. Actualjoin/FDclosure required before any next runtime. Currentpure5627/715 caller and envhelpercorrections remain source-only.


### Current capacity disposition and remaining independent work (2026-11-15)

The required full strict-gate retest is **blocked on local Home capacity**. The four earlier failed gates remain failed; the current-source focused results do not replace a complete `scripts/check.sh --require-web --with-build` pass. STG-002 remains in progress while independent checks continue.

The exact six-environment metadata probe ran as `rtk proxy .venv/bin/python .scratch/stg-002/capacity-disposition-v1/env-fiemap-v1/probe2.py --source-sha256 662f824babdd278e78f764881a7bcdd1159fcb3170d74490556a21612def87c6`. Actual session11294, terminal4f67a9, exited0 with all FDs closed. Report93aef602a7337bdac5b2f3e7fcbc179d80f06a3b129e94ba82eabe83037e3b87 and outer0f995df323c61c8998de6863344213f917970ad7ca517e55431699790817ae57 cover all24,757 files, with zero holds or unattempted files. Only82,939,904B mapped as unshared; the complete physical union plus unmapped-block allowance is at most279,166,976B. The earlier589,004,800B environment estimate is superseded. All recorded historical fields matched; missing historical atime/interior-parent facts for14,309 files remain explicitly unknown, with full current metadata bound before/after. No original bodies, SQL, processes, guards, mounts, capture or cleanup were accessed by this probe. The first incomplete source draft was caught before execution and retained.

Final disposition88ea7c874ff9007cd78e6bef7039d2fd610e2515ac81da20ecb896ed09f9503a finds that the reduced553-file fixture plan plus environment candidates provides at most428,806,144B after the reserved360,710,144B persistent-output budget, against a708,939,776B gap at the last measured checkpoint. This is a budget finding, not a claim that every possible future cleanup is impossible. Saved-only fallbacke2f12cd1 identified no clearly qualified sufficient alternative. Its first64MiB read truncated the saved JSON and failed as tool562f63; a new read used the pinned archive's exact72,269,684-byte expanded size and CRC without changing the original150,000-entry inventory bound or inspecting original fixtures.

No new fixture or environment files were removed. Opaque plan ce1b2c59 remains source inputs only; no actor exists. Environment helper3428790a/e010 remains unused. Formal review5a9f0c3c records stale guard authority, missing cumulative output enforcement and output/restore custody blockers; no v2 helper was created.

The unchanged full-gate admission floor is5,905,580,032B (5.5GiB) free on Home, with the existing5GiB hard launcher and384MiB Root floors. Additional external capacity is required;2GiB is the recommended increase for remaining checks and evidence growth, while actual floor measurements decide admission. Independent job-recovery/database validation continues using the current5,627-identity/715-scope lineage. Neither NFS test export nor production storage has been touched. STG-003–008 remain unstarted and stages4–5 remain draft.


### Focused job-recovery run (2026-11-15)

The frozen launcherccc6cfd8/harness825dc61a passed Root54b3df96 and peer2d6db131 source reviews. Runtime7726d43d admitted one whole default root+/management recovery workflow. Actual `rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/later-functional-job-recovery-v1/launch.py --harness-sha256 825dc61a0b83f8e51aea27d7682df9576fed83e6b6764c220d46d876df65e1c8` session3587, terminal189a76, exited0; the actual fixture child also exited0. There were no monitor errors or post-check uncertainties. Source6b77/1270 inputs,13 tools and inherited environment remained unchanged.

Outer9e68fb81257de7ea405808747b0277e9bc8458b201f0c59ebfc0bf85b4729048 binds53 sampled births plus2 owners,20 strict disappearance events/8550B and exactly two new restrictions: the fixed recovery workspace and entire privatei5. The retained footprint is8,462,336 allocated upper/9,054,664 logical bytes/405 ordinary files. Home5,173,714,944B and Root472,399,872B remain below full-gate planning capacity. No removed short-runtime path is invented.

This run first exercised the reviewed pure current5627/715 caller e63fae2d (Rootabfc16b8/peer26816458) successfully before its application child. That inherited guard does not include this run's55 new identities. A new actual5682/717 observer, bound to the real outer and recovery-specific CLI/worker/browser evidence, is being finalized. No next application, full-gate, task, stage, installed, production or NFS acceptance follows from the launcher's return alone. The expected failed-attempt CLI reader may return nonzero; that must remain distinct from real worker exit/drain failure.

The remaining16 build-marker cases have source preflight9863b76b/pins65bc1cec only. A standalone engineering allowance2GiB plus512MiB Home reserve may fit, but is not a measured hard peak. Their owned temporary workspace must be outside the checkout. No build test, install or workspace creation has run; fresh current-cohort/source/tool/path/capacity admission remains necessary. This standalone check cannot replace the required full strict gate.


### Independent recovery closure passed (2026-11-15)

Frozen observerf8fcd5a6/pins88674d2d passed Root6593c4ed and peer2af654be reviews. Runtimeb9fadf90 admitted actual `rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/later-functional-job-recovery-post-review-v1/verify_post.py --script-sha256 f8fcd5a6cd8d2906a1758ba8a0a33a50dbea8f3555825b47c53c748ff1d971d1 --output-leaf verification1.json`. Session78292, terminalaf9355, exited0. Proof05e28545c4f98607a4c614518d821b86e5f8753ef2439260f43b740aee646438 and outer9f947119439066e3a3fb93c58f02e108c26fd4696ffc4ca7f701e51c7277054c verify all5,682 recorded identities absent before/after717 restrictions, the unchanged full trusted guard semantics, source6b77/1270 inputs and13 tools before/after, current privatei5 marker and exact footprint, and both profiles' retained outcome/browser/API/SQL-owner closure. Each profile's five real workers exited0; the original failed-attempt reader correctly returned30. No forced kill or worker error was concealed as an expected reader result.

The first Root source-review attempt80cc30 failed on an assumed saved-pins field name before any review-file write or runtime; corrected review used the producer's actual transitive_launcher_source_dependencies key. Its failure is retained in Root6593c4ed. Earlier source and disabled template remain unchanged. Latest Home5,141,381,120B/Root472,399,872B does not satisfy full-gate planning capacity. These are source-focused results, with no full-gate, task, stage, installed, production or NFS acceptance.

Next independent work is the complete six-journey database fixture and16 build-marker cases. The new pure current5682/717 caller and database launcher are source-only preparation. A concrete evidence-serialization issue must be handled before the next launcher: the existing recovery pre-guard.json is13.2MiB, so recursively embedding two full prior proofs would exceed the unchanged16MiB writer cap. Preserve each full nested proof losslessly as bounded gzip/base64 JSON with lengths, SHA, CRC and roundtrip checks plus typed summaries; keep all actual observations, source/trust/cohort/scope checks and prior records. No writer-cap increase, dropped metadata or skipped guard is authorized by that representation change. No next application has been admitted.


### Database preflight failure and current host prerequisite (2026-11-15)

The new current717 caller5348a8f6/pinsa4b29c7f passed Root6511522f and peer607646de source review. Root actual18171, terminalba0354, exited0 on14 pure codec checks, executing only four named codec AST functions. Resultc8e122c9/outerec16c466 proves complete saved-proof roundtrip plus corrupt SHA/CRC/base64, declared-size, encoder and decompression-bound refusals. The actual canonical JSON is8,999,165B and gzip657,750B. No guard, app, SQL, original fixture, process or cleanup action occurred in those codec checks. The16MiB writer limit and every nested evidence field remain intact.

Database launcher9ea64089/harness731fffb9 passed Root6e7a6445 and peer2d44814c; runtimed67906f3 admitted the complete six-journey fixture. Actual `rtk proxy .venv/bin/python -I -S -B .scratch/stg-002/later-functional-database-v1/launch.py --harness-sha256 731fffb972d3d11b3cf9bd11e2866dbdaae68c21ea5c0b4699be79d3c86c125f` session73213, terminal1c102c, exited1 during the inherited process guard. It encountered EACCES on/proc/3990073/cwd, then correctly refused that unapproved PID. No application Popen, log or privatei6/workspace creation was reached; Root independently observed those paths and expected runtime artifacts absent after terminal return. Only source-before, agent-docs-before and roots-before snapshots exist. Failed outerf784da518ac851a620dfed9b230d9fff3565ca5a8dc8b98c958a6b9981793683 remains failed; no database UI assertion ran. The failing launcher and original unapproved process births were not durably recorded and are not invented.

Read-only current-process audit `rtk proxy .venv/bin/python .scratch/stg-002/db-preflight-process3990073-v1/inspect2.py` exited0 asf6dcb8, all FDs closed. Summarybe2de967/candidatecd7f7a3d/outer2ef040b2 establish currentPID3990073/start98200722 as a live UID1000 session71 SSH mediator, bound before/after to exact root parent3990028/start98199107 and systemsshd1250/start699, with matching logind/systemd metadata. Its cwd/exe/root/maps denials remain preserved. Current facts do not retroactively establish the original failing UID/start. The earlier commentary inference of root ownership was corrected; the original trace supplied no UID.

Independent source audit8525fda3 confirms that the retained session70 mediator is also UID1000, but its exact identity and all older records are SHA/context-bound. The frozen nested guard has no supplied-record update seam covering session71. No exception, new adapter, signal, privilege, security, mount, production-data or credential action was added. Live validation requires normal session closure followed by the full unchanged guard, or adequate protected observation and separately reviewed exact-identity integration preserving every old record and check. An authenticated candidate is not a stopped-owner receipt or automatic permission exception.

A minimal database-v2 sibling preserves v1 and changes only its evidence BASE. Launchera479bdfc/harnessda4b348e passed143-pin source checks, peer1aeb650c and Root9c57b57a. Its future post-observer remains disabled; it has not run. Fresh host qualification/full717 proof, workspace+i6 absence, source/tool/capacity checks and separate admission remain required. The16 build-marker cases also remain unrun; their disabled source skeleton is retained with actual DB/current-guard fields NULL. A narrow startup-FD custody fix is the last source handoff item being finalized. Neither database nor build results may be called passed. Full strict-gate retest remains blocked by external Home capacity under the unchanged5.5GiB planning floor.


### Blocked execution handoff (2026-11-15)

STG-002 is **blocked and unaccepted**. The full Stage3 objective and all eight packages are retained; STG-001 alone is accepted at0336a90. No task completion, commit, deployment, publication or stage acceptance follows. Current selection stays on the blocked task; stages4–5 remain draft.

The final source-only build handoff is final-build-focused-v2: source3cdbcfe7/harness4f29860b, exact44-line diff09064623, static receipt a84a2395, peer35290ba5 and Root1318bdbd. It narrowly fixes ownership of startup runtime/log descriptors before fallible checks, retains all27 non-main definitions, command, monitor, writer and floors, and preserves v1. Actual DB/current-guard fields are NULL; launcher and post-observer remain disabled. No Home build parent, test, install, guard or original fixture operation ran. All16 build-marker cases are still unrun.

Fresh prerequisite auditeedb3327/source123509bf verifies unchanged source6b77 with1270 inputs and current main HEAD0336a90. Home has5,129,367,552B available against the unchanged5,905,580,032B planning floor, a776,212,480B gap; Root472,383,488B still meets its384MiB floor. The exact current session71 candidate3990073/start98200722 remains present. No successful fresh full guard, database workflow or build acceptance is inferred.

The same capacity condition has persisted across more than three consecutive goal continuations while independent indexed, observation, recovery, codec, source and static work was completed. Remaining live database/build checks are also blocked on current host-process qualification. No existing frozen data-update seam can qualify session71; no security weakening, generic process/session exception, old-source mutation, signal or privilege change is used. Current authorized independent source handoff work is complete. The goal is blocked pending an external prerequisite change.

Resume after enough Home capacity is available for the existing planning floor (+2GiB is recommended headroom), and the host process has normally exited with the full unchanged guard succeeding, or adequate protected observation/new exact-identity integration has been reviewed. Revalidate source/tools/capacity and workspace+i6 absence before admitting database-v2; then obtain its actual result and independent closure, finalize/run all16 build cases, and run the **entire** strict web/build gate. Only a green gate and final acceptance review permit STG-002 completion/local commit and STG-003 activation. No later task body or authority is inferred. Both authorized NFS test exports remain untouched. The canonical mutable interruption record is .scratch/stg-002/current-handoff.json.


### Broader cleanup investigation requested by user (2026-11-15)

A new read-only project-wide investigation, explicitly including evidence and VM disks, found better candidates than the earlier limited preservation budget. The first recommendation is four obsolete synthetic SQLite copies with2,877,648,896B (2.68GiB) of currently nonshared data. Ownership is UID/GID1000, mode0600, one hard link each; no matching FD/inode/map reference appeared in readable same-UID views. Protected views were denied and other UIDs were skipped, so complete live-use absence is not claimed. Preserve concise source/spec/results/closure evidence and original locks/sidecars; retiring regenerated data does not require another lossless archive by default. The exact four paths, sizes, checks and further candidates are recorded in .scratch/cleanup-audit-2026-11-15/README.txt and summary.json. The earlier NO-GO was limited to its qualified candidate set and reserved preservation protocol, not a proof that project-wide cleanup was impossible.

Seven apparently inactive VM overlays total20.86GiB allocated (14.93GiB on Home), but need retention/backing-chain/ownership confirmation. QEMU19855 actively holds a four-layer chain plus seed totaling30.89GiB allocated; preserve those files. Dirty worktrees contain303 distinct uncaptured source/contract blobs; build/cpr008 also has modified source and27 detached release/fixture HEADs lack named refs. Do not bulk-delete .scratch, build or worktrees. Historical dependencies/corpora share XFS extents, so aggregate allocation is not promised reclaim. Root and Home are separate filesystems.

No file was deleted, VM controlled, archive payload accessed, mount changed or security weakened. No tests ran in this investigation. Actual Home space is unchanged, and the implementation goal remains blocked pending real resource/host prerequisites. This investigation is a concrete cleanup recommendation, not Stage3 acceptance or automatic deletion authorization.


### User-authorized safe cleanup completed (2026-11-15)

The user authorized deletion of the identified safe candidates. Actual `rtk proxy python3 -I -B .scratch/cleanup-audit-2026-11-15/authorized-cleanup.py` exited0: exactly four obsolete synthetic SQLite index/diagnostic copies and16 reproducible main-cache paths were removed. Receipt .scratch/cleanup-audit-2026-11-15/cleanup-result.json SHA256 25de1cbe1480ac3082572a27df003446b3ebe5f1400bd7a11271ab5d167e46f7; human report cleanup-completed.md in the same directory. All1699 Git-visible source/unignored files retained the same aggregate digest before/after deletion; all11 retained original sibling lock/WAL/SHM identities and metadata were unchanged. Results/specifications/commands/closure evidence, all VM disks/backing chains, worktrees, dependencies and production storage were retained. No SQLite/application/test, host-security or mount operation ran. Readable same-UID FD/maps and kernel-lock checks found no matching active use; protected-view/other-UID limitations remain recorded.

Measured Home available space increased2,952,536,064B (2.75GiB), from5,147,615,232B to8,100,151,296B (7.54GiB); Root remained471,302,144B. The prior observed Home capacity shortage is resolved against the unchanged5,905,580,032B planning floor. Fresh host qualification/source/tools/capacity and remaining database/build/full strict-gate validation are still required. STG-002 and the Stage3 goal remain blocked/unaccepted; this cleanup does not resume execution, accept a task or change selection. Original derived database paths are deliberately retired historical fixture locators; regenerate their owned synthetic indexes for reruns.


### Further user-authorized old fixture retirement (2026-11-15)

The user authorized deleting old material no longer needed. The completed bounded cleanup removed276 obsolete dependency/cache directories,1,688 synthetic index/pressure payloads,6,259 obsolete web report/cache files and one redundant unpacked OCI tree (11 files, exactly matched against the retained original TAR). Main1,699-file source/unignored aggregate, main+98 affected historical checkout signatures/Git registrations and both temporary source mirrors were unchanged before this record update. Original interlocks/sidecars, current continuation, screenshots/failure evidence, active dependencies/browser, active VM chain/seed and seven unique-state inactive overlays were retained. No application test, SQLite/init, VM lifecycle, mount/security, production payload, deployment or publication action ran.

Actual Home availability rose8,078,630,912→13,767,094,272B; Root471,281,664→8,513,101,824B. Combined observed increase13,730,283,520B (12.79GiB), separate from the previous2.75GiB cleanup; concurrent per-agent deltas are not additive. Canonical report .scratch/cleanup-audit-2026-11-15/retirement-run/README.md and completion.json SHA256 8c2812bdb2fa581203834b4638b9433bf9ace73f6b5fb9fa0094f0af12742681 include exact retirements, failed preparation/summary/verifier attempts and successful reconciliation. Independent verification confirms1,665 Root payloads absent,15,871 original interlock/sidecar identities unchanged and all five active VM-chain/seed identities unchanged; the corpus pass preserves332 controls. Capacity shortage is resolved. STG-002 remains unaccepted and selection unchanged; fresh host qualification/source/tools/capacity and remaining database/build/full strict-gate validation are still required. Stages4–5 remain draft.


### Resumed native validation after authorized cleanup

The user reactivated the complete Stage3 goal. Actual capacity now exceeds existing planning floors; old SSH3990073/4012196 are absent. New protected SSH process visibility is not a prerequisite of the supported source fixture runners. Independent validation review confirmed that scripts/check.sh and native owned fixture drivers isolate credentials/authority, allocate new local roots, check exact owned child/browser identities and preserve failed workspaces; their implementation/contracts have no dependency on the incidental717-scope/5682-process historical wrapper lineage. Preserve those historical wrappers/failures unchanged. This finite native validation protocol supersedes their execution-only admission requirements for new source checks; all repository acceptance checks, archive exclusion, confinement, ownership and production boundaries remain required.

Revalidated all1270 frozen source inputs against6b77da4d. The next action is the entire supported six-journey database UI/REST/CLI/MCP driver using a fresh owned workspace and short runtime parent, then all16 build cases through the entire scripts/check.sh --require-web --with-build gate with a fresh outside-checkout TMPDIR. No split-basetemp adapter or skipped phase is needed. Commands, tool identities and actual outcomes live under .scratch/stg-002/resume-native-db-1 and the subsequent fresh gate directory. STG-002 is in progress/unaccepted; only the complete required results and local delivery permit advancing to003.


Native remaining database acceptance completed: exact planned command in .scratch/stg-002/resume-native-db-1/preflight.json ran as actual23397 and exited0. The native result .scratch/web-database-stg002-resume1/result.json SHA2563e0e2d34331b34b51996f703b724c06d02fbc6fd54471343a06c0e6bb132ac6a proves all six initial/reopen/restore-held journeys at root and /management passed with completion proofs,12 actual worker exits0, six Caddy exits0, API/SQL/control closure and removed owned runtime. Independent browser-birth checks found all six absent; sandbox and TLS verification stayed enabled, with no forced kills. CLI watch/events/progress and all14 read-only MCP tools participated. This is owned source acceptance, not installed/production/NFS proof.

The entire supported strict web/build gate started as actual98660, with native child4088996/controller4088989 and frozen source6b77/1270. Exact command, initial capacity and log/exit/source result are under .scratch/stg-002/resume-native-gate-1. Source edits remain frozen. A bounded read-only acceptance audit identified one remaining evidence combination: concurrent target/placement CAS with both queued and retained terminal jobs. A finite post-gate realSQLite/process drill is being prepared under resume-cas-drill using existing exported fixture APIs; it does not replace any strict-gate phase or relax one SQL owner. STG-002 remains unaccepted.


Native gate98660 remains running with observed failures in the two real HTTP benchmark fixture callers. The first failed warmup-driver path is under fresh external TMPDIR.s3g1, while benchmark parent/child containment deliberately requires repository .scratch (benchmark-indexed-reads.py1304/1359). Independent scope review found exactly two real api_load callers; direct native-driver tests already use owned repository scratch. The earlier claim that all default test fixture paths support external TMPDIR missed this boundary. No guard is weakened and no source changes occur during this frozen run. After actual terminal/traceback, repair only these two test-owned fixture placements through existing benchmark.prepare_workspace(None), retaining exact locators, source denial/count/deadline checks and external generic TMPDIR needed by installed_cli. Then run affected cases and the entire strict gate again on freshly frozen inputs. Diagnosis and finite next order are in .scratch/stg-002/resume-native-gate-1/diagnosis.json. All six database journeys remain passed; no gate/task/stage acceptance is inferred from this running failed-attempt evidence.


### Corrected native HTTP fixture validation and fresh full gate

Native gate98660 actually exited1 after2failed/13,976passed/52deselected in3376.11s. Full traceback confirms both owned HTTP benchmark archive containment refusals; source6b77 was unchanged before/after. Gate log SHAe0de34df36ee9a6f8d82b3e5900ddd8e283a2d6e79328d27ccc77f2693e050b3. Independent finite closure review08544701 confirms old controller/native child and failed pressure producer absent, ready+closed(bytes0) journal and empty stderr; its exact producer rc was not recorded and is not invented. Original socket paths remain preserved.

Applied only the reviewed two-test fixture-placement patch8cf35d00: benchmark.prepare_workspace(None) supplies owned repository scratch for real HTTP fixtures, with exact locator files in ordinary external pytest temp roots. All containment/source-denial/count/deadline behavior is unchanged. Actual14625exit0 passed all3affected service/HTTP cases in45.31s; formatting0. Complete1270input comparison confirms only those two test files changed; runtime/human contracts/invariants/ADRs remain unchanged by this test repair. Corrected deterministic manifest source-after-http-fixture-placement-1.json identifies7ad411f56f62b1c35bfc0cc0ddb5832b605e5b657859571e47509e252cc4c8a6, with explicit canonical identity algorithm.

Actual CAS drill3e0d6b exited0 onowned-001: competing placement and target edits each have one success/one classified409; both queued SYNC and retained cancelled PLAN native rows/specs/scopes/events/idempotent replays remain byte-identical across changes and genuine same-lock close/reopen. Archive/provider roots remain absent. V1 renames the newly desired target; exact v1 source/result are retained. A reviewed one-line v2 instead renames accepted original/default and will run onfresh owned-002 after current gate terminal, preserving all other assertions.

The ENTIRE corrected scripts/check.sh --require-web --with-build started as actual18654 (native4119884/controller4119877), fresh external .s3g2 and unchanged tool/browser paths; initial Home9,713,917,952B/Root8,513,097,728B meet existing floors. Source7ad411/1270 is frozen; exact plan/command/log/exit/source/capacity evidence is under .scratch/stg-002/resume-native-gate-2. Await actual terminal and all required phases, reviewed CASv2 and final acceptance before completion/local commit. STG003–008 remain unstarted; both NFS exports untouched. No security/host/production/deploy/publication or schedule action occurred.


### Final STG-002 acceptance (2026-11-16)

Corrected native strict gate actual18654 finished0, native0, all28ordered phases. Final source7ad411/1270 matched before/after and independent final recapture. Backend13978passed/52deselected in3289.34s; wheel/sdist and3lockedprofiles passed; web4665unit/5051uniquecombined in95files,16built-browser and real200%zoom passed. Real API read/indexed/observation/recovery/database families passed at both prefixes, including all six DB initial/reopen/restore-held journeys. All16build cases passed51.13s; no skipped source-browser cases. Source/owned evidence is not installed/NFS/production acceptance.

Independent lifecycle audit dff2120b29a6833a82c9ce64f6fe6f66a72702a58bec23b7b7bcb877af128469 directly binds57native artifacts/14profiles, all rehashed by Root. Native indexed proof claims only Caddy closure; expected recovery reader30 remains preserved and is not relabelled. DB12workers exit0, held API phases0 and all native completion proofs hold. Actual controller4119877/native4119884 are absent after parent join.

Reviewed CASv2 actualceb69fexit0 (script6b3a40bad6d8b516b637233fc6ffe4da83c8f8b4b897c0b4d1b5acf51f03855e, result a3959f4f1a72a51a48aeb4cb5872bc750009f481b9ed2bfe5d9e83cf15889b5a) directly renames accepted original/default while queued SYNC and retained cancelled PLAN coexist. Each placement/rename race has one winner/one classified409; native/public intents/specs/scopes/events/idempotent replays stay exact across true original-lock reopen; one repository, no archive creation/provider effect. V1 outcome/source is retained separately.

Final Root audit `7f23a35707a6efebc642b9a644b648acc52c789ba9275fa227230bfa8c9132f7` verifies every required phase, result/log identity, actual exits, source equality and all57native artifact hashes. Git diff whitespace check0. No invariant/ADR/human workflow change arises from the two HTTP fixture repairs; they comply with existing containment and retain locators/failed data. Documentation dispositions above and server.md note remain final. Stage3 active; only002source/owned acceptance/local delivery complete,003–008 and two authorized NFS exports remain unperformed.
