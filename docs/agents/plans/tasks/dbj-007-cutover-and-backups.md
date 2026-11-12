# DBJ-007: Implement migration, backup and authority cutover

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-006](dbj-006-recovery-and-scheduler.md) |
| Owner | Codex, authorized stage-2 execution |

## Outcome

Provide an auditable transition to database-owned state with a tested recovery path.

## Required context

DBJ-002 through DBJ-006; legacy config/operation/intent/host stores and format validators; `docs/agents/release.md`; migration-and-recovery; sources S3–S4.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Build dry-run inventory/validation and an idempotent migration ledger. Import configuration and exact historical evidence without constructing runnable jobs from incomplete legacy records.
2. Require actual admission freeze/executor drain, disabled old schedulers and consistent protected backups before authority selection; validate counts, identities, digests and schema compatibility.
3. Select the new owner atomically and ensure compatibility routes delegate to it. Block old installers/binaries/observer paths from remaining independent mutation authorities.
4. Add database-aware backups and restore verification. A selected authoritative mode with a missing/future/corrupt DB fails closed, not back to legacy TOML.
5. Restore execution paused under a fresh deployment epoch, fence prior workers and reconcile DB/NFS skew before any retry. Preserve secret references and protect exported history.
6. Implement the downgrade barrier and documented export/reconciliation procedure; do not offer automatic rollback after new owned state exists.

## Acceptance criteria

- Repeating or interrupting migration cannot duplicate jobs, lose operator intent or create two owners.
- Legacy unknown outcomes and original namespaces remain preserved, inert and discoverable.
- Backup/restore drills cover DB-behind-NFS, NFS-behind-DB and surviving old workers.
- No fixture migration touches production configuration, locks, credentials or archives.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Create/update database backup/restore and migration/downgrade instructions with explicit prerequisites and irreversible boundaries. Keep release/execution evidence out of the human runbook.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

The procedures below are required; result cells distinguish focused checks from
unfinished package acceptance. Record real file paths and exact commands.
Use real SQLite/process/storage boundaries where the procedure requires them; mocks
do not prove those properties. Full details are in the
[testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Required procedure | Result | Evidence |
| --- | --- | --- | --- |
| Unit | Test source-version acceptance, migration checksums/phases, field mapping and forbidden legacy replay. | pass | Native11/12, exact import/unknown history, restore, policy, original locks, helper closure, selector and runtime checks pass in the final13221-test backend gate. |
| Integration | Run end-to-end migration/cutover/abort/restore on real DB and legacy temporary archives, injecting failures at each selection boundary. | pass, source/owned fixtures | Final32actual SQLite/root-service-root CLI cases230.76s and final full gate; original-root-lock, stopped process, lineage, DB/artifact skew, held graph and exact interrupted completion proofs below. |
| Functional | Follow the operator runbook in an owned deployment fixture, verify old admissions are refused and new reads/jobs use one owner. | pass, source/owned fixtures | Final56cases75.63s on exact source: trusted-TLS root/prefix Save/Sync, positive persisted progress, fresh CLI, offline verifier, fourteen MCP tools and process reopen. Strict gate also passes built-UI/REST/Caddy/indexed/reconnect/recovery workflows; owners join normally. No installed qualification. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | pass | 222human documents/34helpers align; final18page/974link/15parser-form review,21package dispositions,11private golden models/290roundtrip cases, reviewed wire pins/278types/112routes and162wire regressions pass. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | pass, attempt2 exit0 | 13221backend,4536web unit/4907combined,16built Chromium,zoom,owned API/Caddy journeys,three wheel profiles and16wheel smoke pass. All1187inputs unchanged; exact log/artifact proof below. Attempt1 and every failed correction attempt remain retained. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated on2026-11-12 after DBJ006 acceptance/local commit
`1f4357a10fd35480c7b311a3007eae9e2728f35a`, with a clean working tree and no
competing selection. DBJ002–006 are completed. The sole selector continues stage2;
only newly eligible DBJ007 is loaded, DBJ008+ remains unread and stages3–5 draft.
The actual schema has ten checksummed migrations; authority remains unselectable.
The accepted schema10 wheel is retained with186matching modules, SHA256
`ad166f7e38e24929d66ec488674b4dac7ff82d510196efc8f9912a1f4a166394`.
Its separate accepted-commit proof
`.scratch/dbj-006/schema10-wheel-from-gate2/accepted-commit.json`, SHA256
`c436777c9b915a6cd99d58f262799456314e609d186e083b0ccd8f01b7ced348`,
binds all module bytes to1f4357a without rewriting original provenance.

Root is sole primary writer. Three read-only inventories cover recovery/restore
and real process fencing, legacy import/provenance and disabled schedules, and
authority/bootstrap/compatibility/installer seams. Root reviews migration/recovery,
ADR168/INV025, source references S3–S4, release safeguards and actual database
operations progressively. No implementation starts until the exact authority,
drain/import/backup/cutover/restore/downgrade choices and file ownership are recorded.
Mutable coordination stays in `.scratch/dbj-007/`; this task owns canonical status
and acceptance evidence. All previous histories and uncertain legacy outcomes stay.

Scope remains source and owned temporary fixtures. No production configuration,
credentials, locks, archives or data are accessed; no push/publication/deployment,
live schedule activation, NAS/mount/security change or initialization of an existing
archive is authorized. Imported schedules stay disabled pending a separate operator
transition. Source cutover/restore drills must exercise actual SQLite/process
boundaries and preserve the difference from installed/production qualification.

Initial inventories and exact baseline hashes are retained:

- Recovery `.scratch/dbj-007/recovery-inventory.md`, SHA256
  `a903adf2f0b9ff594e1943ba47aeebdb136814ad4a2a4204bbce1af0cd4ddf80`;
  32-source companion JSON SHA256
  `c2bd89e64ba848fc47a3db7a1066c8766e3f7827b2c1f1e576370835c894a21f`.
- Import `.scratch/dbj-007/import-inventory.json`, SHA256
  `f488bc61d529714d0486f758d46e45f9c026fb37339be5fd60baa8d0ddd8bb9d`;
  private implementation plan SHA256
  `532e1c9ba67f6fe669bfe3fd5ef3a481a1bf13bc12520d3aa97c124a6eb94ee2`.
- Runtime `.scratch/dbj-007/authority-inventory-transport.md`, SHA256
  `82cde99fda16e9e6940cf1e09197ef610630e44d5eb1094898d5ef8b7f966821`;
  26-source companion JSON SHA256
  `3274c15444cb0877d887a2fd892991213075236b3a0b0ceb9dce9e88b356161d`.

Findings: ReadIndex creates a missing main database; SQL restore cannot rotate
execution identity without removing an old trigger; copied databases retain the
original lock-inode binding. A backup may predate a still-live attempt entirely.
There is no production selector or selected runtime factory. Legacy helper config
installation and host timer changes need independent guards. The collector reads
installed TOML, which would ignore SQL Save. Legacy receipt/disposition key hashes
cannot reconstruct a Basic subject or executable command. Existing trigger-dropping
tests and injection-only fixtures cannot serve as the new acceptance proof.

Amended ADR168/INV025 and new human `docs/database-authority.md` before implementation.
Reviewed S3 PRAGMA and S4 Online Backup primary SQLite references (actual2026-11-12),
release safety, authoritative/non-disposable database operations and actual source.
Selection lives outside rolled-back SQL; explicit database opens require existing
identity. Same-lineage restoration preserves the original owner inode, rotates logical
execution without resetting claim high-water, and holds every restored nonterminal
job until fresh external fencing/effect reconciliation. Native admission freeze
permits existing report drain but no fresh product/job/action/calendar write. Legacy
history is inert and retains exact namespace/evidence. Scheduling stays closed.
No new runtime dependency, concurrency, archive deletion or consumer change.

Exact isolated ownership from accepted1f4357a: `.scratch/dbj-007-import` owns
authority models/schema11/import/read-only source readers and a narrow Library
initialization-unit refactor, with real import/schema tests. `.scratch/dbj-007-restore`
owns existing-only ReadIndex/backup, schema12 restore/hold/fencing and real process
drills. `.scratch/dbj-007-runtime` owns protected selector/runtime/configuration,
compatibility guards, helper capture/native-rootless installer guards and selected
public functional fixtures. Root owns current SQL product policy/read projection
integration, private maintenance CLI/orchestration, human contracts, shared schema
registration/wire integration and final gates. Each private worktree has an independent
locked venv; no shared primary UV mutations. Owned patches require hashes and review.

Frozen shared identity binds archive/controller/original lock inode/bootstrap,
generation/current schema/import verification digest. Live TransitionGuard validates
external/kernel evidence outside SQL, then holds a pure local token guard through
COMMIT. Stored booleans or old proof files never supply current fencing. Deliberate
running startup uses protected qualification and a strict current kernel/cohort
provider; unsupported/missing qualification denies. Owned finite actual-child
providers are source fixture proof only. Installed nondelegated cgroup/confinement
qualification remains a separately authorized rollout prerequisite, with no host
cgroup, mount or security mutation in this work.

Root SQL product policy captures coherent Library export between immutable audit
prefix reads, retains independently checked bootstrap, and passes only pure frozen
data to filesystem source threads. Native selection/refresh/health commits require
the exact audit witness; no SQL lease spans model construction or archive I/O.
First focused run `.scratch/dbj-007/root-policy-tests-attempt-1.log` has6pass/1fail
2.30s: an assertion assumed repository display order; implementation returned the
correct saved repository in preserved configuration order. Corrected exact membership;
broader policy/ingest/reconcile/health run
`.scratch/dbj-007/root-policy-tests-attempt-2.log` passes28tests29.67s. First lint
flags the sixth explicit witness argument; annotated its commit purpose. Second lint
flags a fixture re-export annotation and exception-string style; corrected using
repository conventions. Types pass in both attempts. Preserve these failed checks;
no task acceptance or selected production authority is claimed.

Further root read regressions pass34tests27.07s in
`.scratch/dbj-007/root-read-regressions-attempt-1.log`; whole-project types pass
with0errors/30baseline suppressions/75warnings, and documentation alignment passes
222human documents/34helpers. These are focused checks, not the package gate.

Restore design review found the empty-queue trap: an older image can omit newer
jobs, permanent key bindings, Library versions/audits or schedule decisions
entirely. Release must preserve/reconcile the complete current authoritative graph
and known claim high-water, not merely classify restored nonterminal jobs. Missing,
corrupt or unmerged newer authority retains a global admission/execution hold;
lost original keys cannot become fresh work. This requirement is in ADR168 and
the human runbook. Native12 may replace the original execution-control trigger
through its append-only forward migration, retaining every old guard plus the
sealed-restore exception; runtime trigger removal is forbidden.

Reviewed runtime helper/config partial1 patch SHA256
`e314ef8cfacf84b119184823a297dfa52bc1f81d6a1d49de7a5efd3391ac759e`,
manifest SHA256 `748f31873c2352ed6e545fb5cdbb58bf8d163deecce9ee9a45990fe9597cb40d`.
Root integrates18 dependency-independent files; selection module/tests are withheld
until the native models land. Exact before/after integration proof
`.scratch/dbj-007/helper-partial-integration.json`, SHA256
`8b4650f42d40030db328eeb5cbfc8773819197e8f1ee03a366439110aecef1c2`.
The owner reports416 stable helper/config/installer-boundary tests33.04s and records
all earlier Literal/style failures in the immutable manifest. This is not complete
runtime/cutover acceptance. Root's actual integrated helper run
`.scratch/dbj-007/helper-integrated-tests-attempt-1.log` has752pass/1fail/5setup
errors62.31s: two stale9-file assertions cause five setups, and an exact six-module
loader fixture omits the new seventh guard. Corrected root daemon vector passes
with borrowed-lock checks; owner fixes the two remaining count assertions separately.

New captured helper role `helper_authority_module` is mandatory. Root web release
closure/golden adds exactly guard copy+source entries; predecessor SHA256
`df8464c60f260603640b4effa4acdd5715d9d592d80d5b343669d21be6989f55`
is preserved in `.scratch/dbj-007/helper-index-golden/`, new fixture SHA256
`c9e911d058aeed641d52685d08e6e545953d6f9c3400558f19d9a8567ed954d7`.
Existing golden first fails0.65s, then all90release tests pass2.55s; two new missing
guard/source refusal cases pass0.62s. Rootless manifest2 adds only its required guard
source, retaining predecessor SHA256
`734d6f40c1c975cda0a54fd2a54359c4082aefcd262a6a800a7bb10616998b47`
and all old fields; new SHA256
`43f6e36fe6d86c20cf5e9a9d7d25f7937ee9de18d012726679689e175d627d2b`.
Actual native parser/golden test passes1.08s after the owner's observed old-fixture
failure. These are deliberate reviewed format additions, not blind pin refreshes.

Owned test defaults and subprocess server fixtures now use explicit temporary
selection paths; no test reads production `/etc/hfcache/authority.json`. The
application default remains fixed and has no environment bypass. Helper capture
uses its exact indexed standalone guard, not candidate imports. Existing legacy
installers refuse any selected/held barrier, including compatible forward switches;
first deployment may stage the reviewed release before selection. A later selected
release needs separately qualified drain/interlocks/backup/schema+artifact handoff;
deleting the marker is never an upgrade or downgrade procedure.

Added a narrow borrowed-original-flock capability for recovery inside a live
maintenance guard. It verifies this PID's actual kernel FLOCK WRITE record and
exact device/inode, retains the transition validity context, sets existing archive
ownership and runs every normal storage preflight. It never acquires a second
open-file owner, releases/closes the original fd or rewrites its diagnostic bytes.
`recover_stopped(archive_lock=...)` passes this capability through. Real competing
process, invalid/replaced/shared/revoked lock and daemon tests pass47cases3.19s;
types/lint pass after preserving an initial misplaced optional parameter/ordering
lint failure and three test-style corrections. Source profiles without borrowing
retain their original path. Thin native restore-hold checks at resume/claim entry
await the final restore service; no released proof substitutes for a live guard.

Further import integration lands the exact source/schema11/DAO/Library core and
capacity, delegation and host-family refinements. Frozen patch SHAs are
`143a525297857d77f4116a4d5862a268cf25fd4ae63c309a7b1f1d9cd73a5c7b`,
`b6d7f49f68a14e22785d991c9c18a92a78e665cdc8b4de0480afa84ba98ffc73`,
`b3552e67fc8823b25022423fe5f26d0716549c877608a829909cd72ba395830c` and
`2dc63ef4f6d49385bd0aae459384aca1d565aecd8a0caab438fc28f157db97e0`.
Integration proofs `.scratch/dbj-007/authority-core-integration.json` and
`authority-refinements-integration.json` have SHAs
`0d5e58af7e68b59d0c6bc8aa71e74ae8bb859b5397257192a08a2dcfc3793c92`
and `1658060fabd442fb6c0e96c7f9a61a69e8fb04166cc8d9144ba9ec513ace8745`.
The current appended11 SQL checksum is
`7e6af25d8c537d40af3f61151eb242cafd2235d1fa306b1bd538d85880f02fb5`;
12 restore integration remains pending. Root core cohort passes161tests43.23s;
refined import/host/policy cohort passes178tests40.22s. Explicit test types first
find six narrowing errors, then pass0errors after the owner's corrections. Logs:
`.scratch/dbj-007/authority-core-root-attempt-1.log`,
`authority-refined-root-attempt-2.log`, and `authority-core-root-types-attempt-{1,2}.log`.
Inert import evidence has separate native capacity (512MiB original bytes, 1GiB
accounted source storage); it does not consume the operational256MiB job budget.
Oversized legacy history requires explicit nondestructive reconciliation, never deletion.

Ownership refinement: the import owner now also owns private `database_admin.py`,
its private proposal models/tests and actual-process CLI fixture. Root retains
shared integration, contracts, durable fixtures, public checks and gates. The CLI
plan SHA is `556b872a309abcab3bfaccad06d18126cf9a3af57a106885477f9cd642173b39`.
The supported installed transition separates identities: root first seals a
persistent proposal and publishes the fixed external frozen barrier under fresh
drain and approved original interlocks; the service UID then performs native
freeze, pre-import backup, import/verify/select and final selected whole-DB backup,
then closes SQL. Root freshly verifies a private read-only replica and publishes
the final selector. Root does not write the service database or create sidecars
beside it. The external barrier precedes SQL freeze because old API admission
cannot observe SQL. A partial initial marker remains closed and preserved.
Root delegation explicitly names the current configured stable Basic administrator
subject using only its public identity/grant projection and protected source
reference. Audit labels identify maintenance delegation, never a fabricated Basic
login. Passwords, usernames and credential-record hashes are not import identity.

Reviewed and integrated five-file protected-selector delta3, patch SHA
`020a5a7853d9f03ff7dc747bebd1585f4c0421d70eba0b42879c0b22cb0dbbe8`,
manifest SHA `9d52e21180dab60a7b4a54343ef13b264451feda61e0f359b10927657c1f2dc0`;
root proof `.scratch/dbj-007/selection-delta-3-integration.json` SHA
`343f9ef095bfdf8ea7f1697ac229d93ebb15edf5b189563f755847a6aa0b6840`.
Production selection path is fixed; only trusted source constructors can override
it. Root selector/config cohort passes93tests4.26s in
`.scratch/dbj-007/selection-boundary-root-attempt-1.log`.
Six global owned API fixtures now pass their explicit constructor context.
The first edit helper used system Python3.12 against modern Python syntax and
stopped after its first file; rerunning with the locked development interpreter
completed the remaining five without discarding the first edit. This was an
editing-tool failure, not a passing application check. Helper count corrections
pass298tests22.55s; owner full helper/configuration/native/rootless cohort reports
918tests108.19s in its retained `helper-installer-full-2.log`.

A later authority review supersedes the draft protected observer-stop exception:
selected startup must not start any legacy host runner, since its reconciliation
rewrites old active receipts. All new legacy host effects now close after original
outcome lookup; diagnostics and exact original evidence remain readable. The
original observer cohort must drain before selection; new jobs use durable
cancellation. ADR168, INV025 and human contracts record this reason. Startup fencing
uses the actual lifetime API instance lock, not an additional marker lock that a
paused constructor never holds. Selection validation moves inside that lock;
running qualification borrows the same kernel-proven EX owner. A/C own this narrow
capability integration. Full-graph restored authority gaps retain admission and
execution holds, including missing-key/job observations that cannot truthfully be
reported as ordinary fresh404 absence. These changes are still under implementation.

Borrowed-lock/recovery/read-policy regression cohort passes108tests54.10s in
`.scratch/dbj-007/root-lock-and-recovery-regressions-attempt-1.log`. The audited
browser export correctly refuses changed `server_config` source in
`.scratch/dbj-007/wire-export-check-attempt-1.log`; final source/port review and
regeneration await the final runtime patch. Required complete CLI cutover/restore,
old-reader drill, public selected functional checks and strict gate remain undone;
this task is not accepted. No installed confinement, cross-UID/ACL profile or live
archive acceptance is claimed.

Added six standalone private authority golden formats and their strict roundtrips;
none enters the browser registry. The first fixture-generation attempt exposed that
`AuthorityModel` lacked the shared durable serializer. It now inherits `DurableModel`
with the same strict/frozen/hidden-input configuration and unchanged fields/decoder;
its source SHA is `ad285ed58e6834305cd49528cd29d6e42650206c817a43684907f59f3da7091e`.
A subsequent lint attempt flags only an unused type-import suppression, removed.
The actual model/import/source cohort passes336tests7.14s in
`.scratch/dbj-007/authority-durable-formats-attempt-2.log`; lint passes and explicit
Pyrefly passes0errors/1existing suppression. A first type-check invocation selected
uninstalled `ty` and exits1 without checking code; retained
`authority-durable-types-attempt-1.log`, corrected attempt2 uses repository Pyrefly.
Initial golden byte hashes are in `.scratch/dbj-007/authority-golden-initial.json`.
`docs/schemas.md` now describes independent marker/native versions, exact private
artifacts, provenance and limits. Documentation alignment passes222human documents/
34helpers in `.scratch/dbj-007/docs-attempt-3.log`. These remain focused checks;
backup/restore/CLI proposal golden formats and actual predecessor drills await final
owned implementation. Mutable interruption handoff is
`.scratch/dbj-007/current-handoff.json`; canonical task status remains here.

Frozen startup fencing support `78495f5e743be0dc6a639c8640d6bdeab93c8be543fc427f1ac0b06f36bfe829`
adds borrowing of the actual lifetime API EX inode with kernel proof and no
reacquire/unlock. Root integration proof SHA
`a65789f8ebf7fce8f94f093c7f4db1e0c790a5afab33c1781932a22ea2aa309d`;
41 import/selection/borrow regressions pass8.58s. Root Ruff finds four branch/import
style diagnostics, retained in `fencing-startup-lint-attempt-1.log`; exact helper
extraction correction `5fdf71ef3c30b54d0b5926532c6811bcaa19275b83ab4a620fa93fe0b306fbc5`
passes lint/types, proof SHA
`c43f3260328a90897e7ca117851275d4ea4b19abf9fb5b37d9a88221bb3c5177`.
Public Library/indexed REST/fourteen-tool MCP preservation cohort passes31tests
29.45s in `.scratch/dbj-007/public-preservation-root-attempt-1.log`.

Actual accepted predecessor/current native installer parser drill passes11checks
in `.scratch/dbj-007/helper-format-drill-attempt-3.log`, evidence
`.scratch/dbj-007/helper-format-20261112T125331Z-c671dab3/evidence.json` SHA
`0e5ccaadb245c1357af51dddbe58c8ab7dda7cc8b38a03d0f6b92f52940d6bbf`.
Previous native9-helper reader accepts its original tree and refuses the added
artifact; current10-helper reader accepts the guarded tree and refuses its absence.
The actual old rootless schema2 parser reads the additional source entry as data;
that is not a selection permission. The deployment rollback rule records this
limit. All local fixture bytes/inodes/modes/mtimes remain unchanged. First attempt
caught the wrong refusal exception; second retained evidence correctly reports a
failed unchanged-file assertion caused by Python module-loader bytecode creation.
Third disables harness bytecode writes and passes every original parser check.
Both failed attempts/owned fixture trees remain, with no installer/manager effect.
The schema10→12 actual previous-wheel drill is prepared but not yet executed;
it awaits final native12 and cannot count as passed.

Stable pure backup/restore models are integrated separately, source hashes
`84ed1e8bc1ce7c80c27fe61c6f3a03a5e5daac8d0a7abc44b46e88798033e4c1`
and `777e18309f9fae736bea767243937c27dece724c899321003ba0adf3143fdf7a`.
Proof `.scratch/dbj-007/backup-restore-model-integration.json` SHA
`eff5acd9757c75579e97a9e87071f8d6f7d7a2db6c2567a74101b2de0adb2a50`.
Standalone BackupManifest/RestorePrepared golden models and schema reference are
added. Their examples are inert grammar, not a verified image or fencing grant.
The backup/restore services and complete failure/process drills remain pending.

Integrated the exact preliminary backup/restore patch and five real-process/native
test fixtures, then registered11/12 without changing the first ten checksums. Proofs
`.scratch/dbj-007/restore-production-integration.json` SHA
`61099ee9feab9e6658d04967e5af3f308f7dbaa2e0f26c1d5cd4141db8739f9d`
and `restore-tests-integration.json` SHA
`38571ff74358f2a2882bb8b2cdda639a49ca2f1478c08079b4b8bc84fe405188`.
The owned ReadIndex delta intentionally omitted both registry entries, so root
restored11 and appended12 explicitly after an initial context-mismatch patch refusal;
no application test ran with the temporary omitted registry. Runtime/API partial4
lands10exact files, proof `runtime-api-partial-4-integration.json` SHA
`0c31bbfee0a8d655397162b85f7d29b51c635982c5f4da677e2872185faf3a9d`.
This starts no legacy archive/verifier/host runner after selection and retains original
host receipt bytes/fingerprints. Later credential/marker/helper deltas remain required.

Root charges RESTORE_USAGE once and checks native holds before resume/claim replay.
Known original job/key evidence returns first; missing job/action history uses pure
existing-snapshot predicates or a new lease only after closing the prior one.
Current job/schedule/Library/policy reads refuse incomplete restored authority.
Raw maintenance export and constructor structural validation stay usable. First
combined run has50pass/1fail/1setup55.77s: a stale schema test expected the lower-level
ReadIndex exception instead of the new explicit HFAPI023 OperationError, and the
shared controller fixture pinned10 migrations. Both test boundaries are corrected.
Whole types first finds15test-only optional/protocol errors; exact A test delta
corrects them, and later whole checks pass0errors/30baseline suppressions/77warnings.
Root hook lint preserves two import-comment placement failures before passing.
New integration test first fails2cases/17passes10.19s from reading the wrong exception
attribute; corrected actual problem codes and actual child claim pass19cases14.11s.
Controller/recovery/policy regressions pass58cases23.37s. All logs are under
`.scratch/dbj-007/`, with the explicit attempt numbers retained.

Lineage review found that an inode number alone cannot distinguish another filesystem.
The unaccepted preliminary native12 checksum638/source499 is superseded before
package acceptance. Corrected12 has immutable device+inode lineage, initialized in
its migration transaction from the held fd and checked before selected writable
settings. Existing pre12 configuration/jobs/import/freeze metadata requires a fresh
live migration guard; empty/derived-only stage1 upgrades remain automatic under
exclusive ownership. Already12 missing/mismatched lineage refuses without repair.
BackupIdentity and sealed RestorePrepared bind the device. SQL12 is now
`f850c40731af8d4ba4a714753eb84690d67562e85aadc9ceb808d2e873afcb59`;
SQL11 remains `7e6af25d8c537d40af3f61151eb242cafd2235d1fa306b1bd538d85880f02fb5`.
Exact source/test lineage proof `restore-lineage-integration.json` SHA
`f38a18b2b8bc6c76633ca79433251db619743dbdbaecff89933a50e39f0d21ad`;
authority_state-only follow-on proof SHA
`4f617330b057e15592ce5da896a756004d6cdfe695543a286026be0600144730`.
Both draft no-device private golden predecessors remain under
`.scratch/dbj-007/golden-predecessors/draft-without-owner-device/`; reviewed new
backup/restore golden hashes are `55ba1a9890c1bad5d6879f68cfb7843f0b72bb96f842c1d0792711b0d21ab377`
and `55b03faef7f80333aa9e8ce01af263b0317e705454844ccba8d6cacb73b0ba5b`.

A final frozen delivery passes153tests65.44s (44owned+109existing ReadIndex/pool),
all12owned files format/lint/types pass; exact final evidence SHA
`a37deb86dadcb5e7d689a2d5ddb79bd576170f73861905838bf13a6ebfb394f5`.
Root final integration proof `restore-final-delivery-integration.json` SHA
`132a59ac16a06e7bf1db1d48d7c5b72370741e9345e71d5f8ee1ae44e8aa9e74`.
Actual cases include sealed restore crashes/finish idempotence, old live worker
refusal/exact wait/high-water preservation, DB/NFS skew, missing target repair by
appended evidence, global graph gaps with empty queues, wrong-device/missing-lineage
refusal, guarded owned10 upgrade and process crash before12commit. All failed
attempts stay in A's final validation/handoff; installed qualification remains separate.
Root integrated lineage/model/runtime cohort passes342cases71.74s; operational
job/action/schedule budget regressions pass64cases18.92s. Its first invocation used
an incorrect plural schedule filename and ran no tests1.01s; corrected attempt2
is the actual pass. Root whole types and relevant lint pass.

Actual accepted schema10-wheel refusal of final12 passes12checks, all91tables and
schema/identity values unchanged through refusal/current reopen. Native refusal is
HFAPI023/exit20; the actual old server rejects the authority key with HFCFG003.
The first probe incorrectly assumed HFCFG005 and is retained; a valid baseline
and actual error code are now checked. The intermediate638 proof remains explicitly
preliminary. Final f850 evidence
`.scratch/dbj-007/schema10-refusal/format-compatibility-20261112T132629Z-944b195a/evidence.json`
SHA `90424c4e2e3277daf3b78cc9ee1b9398d192342310240d017a668b472b955d6c`.
This creates12 and tests the real10reader; it does not claim forward migration.
B separately reports actual accepted4→12 CLI cutover preserving read rows/owner/
controller/archive and first4checksums among5cases23.96s; its final CLI package
and runbook acceptance remain pending.

Independent root hook review finds no concrete defect; exact6source/line/hash record
`.scratch/dbj-007/read-boundary-integration-review.json` SHA
`e3a2407c11454eb4e3f82bf615bbda841fa2765fc15bf86cffe101fa7fe1471e`.
Human audit covers16pages,10update/6retain, no broken local links/anchors observed;
record SHA `3004791b28edededd3573ed67cc1593c2984900ca4fd717109201ce660209c00`.
Root corrects stale unselectable/tooling claims and the missing authority_guard.py
installation sibling; accepted historical schema8→10/75table evidence stays.
Final CLI examples/dispositions await the final handler interface. Documentation
alignment passes222human documents/34helpers in `docs-attempt-4.log`.

Split-UID review corrects root inventory of approved service-owned legacy state,
keeps root originals/raw backups private and allows only typed nonsecret0640 host
projections into service import. Frozen2file core patch
`2e4ea6982ae5928aeb9bbbd2cee6d017676f495578d48fb7bf48836d273a05d2`
is integrated; proof `authority-source-owner-integration.json` SHA
`515511ea6d894479ca6bdede72da494c9cb122265855a18aa914ff10690bc756`.
Independent review SHA `645017b6ca2268cd73ea21095c6231f407508c06349a81d75981313a47ad3d85`
finds no core defect. The frozen owner's type-log pointer was wrong; original
manifest is preserved and separate correction SHA
`e7732f4e5b1eb0c4252ccc8a723306aa8665bd448c6c386346a0a74db892d706`
points to actual attempt2. Root's first verifier duplicated the scratch prefix;
corrected actual log SHA is verified, with metadata in
`source-owner-log-verification.json`. This core is distinct from pending private CLI.

Required final work: complete CLI restore/reconcile/backup/downgrade/repair handlers
and private durable fixtures; C's actual full TLS/worker/CLI/MCP source journey,
bounded Hub/Basic credential separation, production root marker grants and captured
helper observer-stop closure; final source-pin/semantic export review, human runbook
checks and strict web/build gate. Probe5 already passes real selection/Save/oneSync/
heartbeat/original CLI result and offline verifier, lists14MCP tools, then correctly
fails cold indexed status on the local non-NFS fixture. The owned collector seam
may use existing require_nfs=False with actual witness/files/SQL retained; there is
no public/env/deployment bypass. No installed/root-cross-UID/NFS qualification or
production action is claimed. Task007, later stage2 tasks and the goal remain active.

Final frozen private CLI base is integrated with exact3file proof
`database-admin-initial-integration.json` SHA
`eebc3f308f42fcdbe155d469b8dd072311b13171ddadd94d9b2da1b71e8aba15`.
Its patch SHA is `10912dbc39495812875b7e0b8d26f92ebe4fbd1bf935f0a5ed61447bc6069fca`;
152combined cases pass101.83s with owned format/lint/source and explicit test types.
The separate schema12 test-compatibility change compares the actual runtime schema,
not a stale literal11. Core source-owner proof is unaffected. Raw source backups
remain root-only; service gets only authenticated nonsecret projections/delegation.
All phase attempts/provenance stay in the frozen CLI manifest SHA
`8a97ae62c8b7667e151fb9b9715147ff5bb423f2b3adcf391abb673218c89a10`.

Independent CLI review SHA
`f909bec94dfe0c5d2b6c679d408709e1eb285e47d99f6513c3870485ada0db82`
finds two concrete gaps before acceptance. First, an actual clean controller close
persists `draining`, so strict paused validation incorrectly prevents maintenance.
Exact frozen correction patch SHA
`31830ca6f2000c7e14888df819b6d3401d13a8099ee8181d5462f77d8e450aef`
is integrated; proof `stopped-mode-integration.json` SHA
`7b65e7258782605259f67c0c853de35a080f19f54e28c854b925251c5835f88c`.
Root read-only verification accepts supported native modes only under fresh full
stopped-owner proof. Service CAS to paused holds both the closed external barrier
and live guard through COMMIT, preserving IDs, claim high-water and every job,
binding, attempt and result. All17actual CLI cases pass133.70s, including clean
drain of the real selected API/controller process for all maintenance kinds and
joined intentional SIGKILL with a real queued Sync. Frozen correction manifest
SHA `c8bf948b5dfd40e05fe1dc0043991d9778882f802dac4ccbd834f2a05c07f4c7`
preserves failed edit/probe/test attempts and exact final static checks.

Second, root maintenance must hold the original root configuration and host-action
locks as well as the six runtime service locks: a helper can have passed its
selector check before source capture. ADR168/INV025/server/runbook now require
the separately qualified fixed root descriptor
`/etc/hfcache/authority-maintenance-qualification.json`, original root0600 lock
inodes and conservative host-presence detection. Service keeps its independently
readable six-role descriptor, with no root-lock grant. Missing originals require
separate provisioning/drain; a no-host profile still needs current complete
runtime proof. This correction and bounded completed-backup/downgrade retry
completion remain under B implementation; no acceptance or installed proof yet.

C final credential/selector/helper delta5 is integrated with exact7file proof
`credential-selector-helper-delta-5-integration.json` SHA
`5196c872c6a7e3adedab3d1849092499ad572d107290c04b9133da5ded7633fb`.
173cases pass22.19s,23selector cases3.76s; all owned static checks pass. Bounded
Basic Argon2 comparison runs at startup and binds the exact protected record;
dispatch does metadata validation only. Worker/Hub/public credential distinctness
uses protected values, not different paths alone. Production selected grants need
root-owned marker ancestry; source paths stay constructor-only. Captured helper
observer-stop also refuses new effects. The full helper/installer cohort passes
919cases109.26s, superseding the earlier918 count. Failed global fchown-leak and
unclosed test-SQL-connection attempts remain in C's immutable manifests.

Two new selected-functional harness files are integrated; exact proof
`selected-functional-harness-integration.json` SHA
`1e7483db950720f8b76559199025a9650ddd30cd5dd5c8c9f8adf674eb33d927`.
Final source predecessor evidence manifest SHA
`5dfef9d62266a60bea2f42a335cf150d2af8c1de86a68df2a2fac405f4493409`
has56cases57.30s and33nonsecret closure/artifact records. Both real TLS prefixes
complete parser-generated root/service/root cutover, SQL Save with unchanged TOML,
one Sync, persisted positive bytes, fresh CLI original Envelope, normal independent
offline verifier, fourteen MCP tools/status, clean shutdown and a new process
following the original result with zero additional Sync POSTs. Actual failed-setup
process/stream cleanup is tested. The local collector uses the existing production
`require_nfs=False` constructor seam; source/kernel fixture proof does not certify
installed NFS health or cgroup/UID/SELinux isolation. The harness manifest preserves
all earlier failures, including correct cold-index HFAPI009 and the fixed setup
ordering; final support rerun awaits B's remaining correction.

Root integrated models/import/source/selector/runtime/compatibility boundaries pass
133cases32.74s, whole types0errors/30baseline suppressions/77warnings. Added three
strict private CLI golden formats and compact sorted ASCII control-encoding
documentation; they stay outside the browser registry. A direct constructor probe
correctly rejects Python lists for strict tuples; golden constructors now exercise
strict JSON input. Initial290model cases pass2.16s. Two subsequent lint attempts
find18then1long inert fixture literals; deterministic expressions preserve the
same golden bytes and lint attempt3 passes. Root all-source/test/script format and
lint attempt2 pass. Exact new golden hashes are in
`.scratch/dbj-007/cli-private-goldens-initial.json`. Final actual parser examples,
root/service custody, narrow restore release and source-only development checks
are now in the human guides; final per-page dispositions/link/example verification,
wire semantic review/regeneration and full strict web/build gate remain pending.

Independent semantic wire audit SHA
`8f4a6d041b54dd68c2e7ba30730d677b43601d2ee1d773d18f8c7ec6324657f4`
reviews seven changed source files and five explicit browser context pins. All167
validator hooks match; public model/registry/route grammar is unchanged. Root
verifies each old/new hash before applying only those reviewed pins, proof SHA
`65a851b6f86fa83f4fac47efa03a904c476b34eec0afde2717f680bb78eb3cad`.
Exact original host outcome wrappers keep stored receipt archive/fingerprint,
independent of current SQL policy. Regeneration produces278precise transport types
and112routes; contract IR changes only five context hashes and the source digest,
generated TS only its digest. Actual wire/corpus/cross-language/job regressions
pass162cases33.67s; exporter check attempt2 matches. The earlier export refusal
remains as expected drift evidence, not a waived failure.

Final human review catches and root corrects four remaining details: restore rotates
execution identity while preserving bootstrap/claim high-water; NAS/lost-host
recovery must retain complete owned SQL and external selection/proposals as well as
the four legacy families; the installed link count stays nine while captured helper
artifact count is ten. Existing legacy non-resumption/recovery and historical format
drills remain scoped and intact. Four exact operator shell examples parse without
executing operations; all three CLI golden bytes remain unchanged after fixture
literal cleanup,290model cases pass2.12s and explicit types pass0errors/1existing
suppression. The independent full-page review and final qualification/resume source
delta remain pending; no package gate or acceptance is claimed.

Final root-helper and interrupted-completion patch is integrated against the exact
R1 baseline; proof `root-locks-resume-final-integration.json` SHA
`72bfdc83544f2894440e1a5ad29d3a4369274a968b198d55b180686229b8b57f`.
Final source CLI SHA is
`7e00f38c71e843f04a2f5d61ee944be081c856abdf6dbd2eb0256a5086b7aab3`.
All32 CLI cases pass230.76s with owned format/lint/source and explicit test types.
Final manifest SHA `764a5e183a59ae0cb048de51a9979bf3682519e34f09bf0937f9f09148104010`
preserves34attempt logs, stable-source provenance and the exact predecessor.
The29case candidate passed213.49s; independent review then found supported rootless
binding symlinks refused by presence detection and two omitted retained helper
artifact witnesses. Actual rootless regression first fails1case2.37s, then six
relevant cases pass24.52s. Two unreadable-owned-key/SELinux-metadata cases pass2.55s.
One intermediate proposal-repair attempt has1fail/2pass13.02s before its corrected
11.39s pass; full final32 covers it. No attempt is relabeled as final acceptance.

Final presence detection allows only the two supported fixed protected helper
binary/unit symlinks as metadata witnesses, never follows their targets, includes
the key and SELinux receipt without reading secret bytes, and requires the original
root0600 locks/current eight-role qualification. Missing originals are not created.
Service qualification remains six-role. Independent final closure review SHA
`c07453cd9534fc321868345332df210bab4af7d944478b637d788a4bc3c01956`
closes both findings at exact final hashes; initial review SHA
`7317a2dec55ad2de104ccecce98321bc661467c86ee323a7b7789c75b3764485`
is preserved. Actual child exits74/75 test complete-image-before-proposal and
root-proposal-before-marker interruptions; fresh exact repair/retry retains the
original backup ID/graph/native transition prefix and refuses uncertain partials,
changed graph or export. No schema11/12 checksum or private golden field changes.

C final exact-source runtime/functional cohort passes56cases75.63s; owned types,
lint and format pass. Immutable35artifact manifest SHA
`ffa21d5f4f861a8d7a9205057b5f00e742ade2b2194a0be61e9e1ea8f4d41bdc`
has four actual normal parent/API/database/worker closure records with zero forced
cleanup and the intentional failed-setup cleanup proof. Its32owned files and
three support fixtures exactly match primary. The earlier8fcc run56cases65.81s
remains a named predecessor; initial evidence-writer TypeError/KeyError attempts
changed no source and remain recorded. Root independently verifies all35artifacts,
34B attempt logs, final file hashes and closure facts; proof SHA
`8f4bc3cb4fee6606efe60947d9d60bf1dd1da1a1cfb582e3c0c552b64cbee7d2`.

Final human review correction2 SHA
`27f5c1d7fc87b23c829b131da654cd8f21ae45370433f257f1385f6fe7e75085`
verifies18current pages,973local links/anchors and15actual parser forms, including
repair-freeze and the Status-only ADR update. Earlier reviews stay immutable.
Package dispositions cover21pages (17create/update,4retain), SHA
`f6c5de58b45faea7f77ae771a21fdd2dd6384c8fc7b7bbd8b29224dbd9e4147a`;
schemas has the separate root strict-model/encoding/native-lineage review.
Documentation attempt7 found three old recovery-anchor links after expanding its
heading; explicit historical anchor preservation corrects them, attempts8–11 pass
222human documents/34helpers. Root final format/lint pass; whole types0errors/
30baseline suppressions/77warnings; all290golden cases pass6.24s. Installed
root/service/ACL/cgroup/SELinux/NFS qualification remains separately authorized and
unperformed. Only the complete strict repository web/build gate remains before
package acceptance; DBJ008+ is still unread and the stage2 goal stays active.

Strict gate attempt1 starts on1187frozen non-agent-record inputs, manifest
`.scratch/dbj-007/gate-inputs-attempt-1.json` SHA
`a37e66de3836d003d3abaea7fc2ba1fc2d6d2f923685f6918ee0017aa3eb4042`.
Actual command:

```text
rtk proxy env HFCACHE_WEB_INDEXED_CADDY=/home/tyler/Projects/hfcache/.scratch/web-005-offline-inputs-6q_nipjw/caddy HFCACHE_WEB_INDEXED_CERTUTIL=/home/tyler/Projects/hfcache/.scratch/dbr-008/functional-nss-tools-1/usr/bin/certutil HFCACHE_WEB_INDEXED_RUNTIME_PARENT=/home/tyler/Projects/hfcache/.scratch/dbj-007 PLAYWRIGHT_BROWSERS_PATH=/home/tyler/Projects/hfcache/web/.cache/ms-playwright scripts/check.sh --require-web --with-build > .scratch/dbj-007/package-gate-attempt-1.log 2>&1
```

Gate session12000 is running. Lock/sync, audited export,1211file format, lint,
types0errors/30baseline suppressions/77warnings and222human/34helper alignment
pass;13272tests collected,52opt-ins deselected,13220backend tests selected.
Source/human/fixture inputs stay frozen while it runs. Agent evidence records are
excluded from the manifest and remain the sole mutable canonical handoff. Verify
every frozen input and retain the actual tested201-module wheel/provenance before
acceptance/local commit. No task007 acceptance, new task selection or stage2
completion is implied by starting this gate.

Gate1 finds a documentation-contract failure at
`test_docs_config_contract.py::test_server_summary_covers_every_setting_and_optional_web_helper_defaults`.
Focused exact diagnostic has1failed/26passed1.05s in
`.scratch/dbj-007/docs-contract-failure-diagnostic-attempt-1.log`: the top-level
server settings summary omits the new `authority` key, although its detailed
selection contract exists. Prepared one-row correction remains only in ignored
scratch, `.scratch/dbj-007/missing-authority-summary-row.patch`; the actual
model-key comparison passes against its in-memory candidate. Proof
`gate1-documentation-failure-candidate.json` records old/candidate hashes and no
source mutation. Keep the1187inputs frozen until the remaining backend run ends,
preserve its exact result/failed attempt, then apply reviewed corrections, refresh
owned documentation checks and rerun the complete strict gate on a new manifest.
The first attempt cannot establish package acceptance or a tested new wheel.

Gate1 additionally exposes11setup errors in `test_job_recovery.py`. Independent
focused reproduction first has1setup error2.35s; complete unchanged-module
diagnostic has9passed/11errors60.43s. All11 errors are the same stale fixture call
at line385: the shared controller fixture now accepts `tmp_path`, while this
caller still passes `monkeypatch` as a second argument. Actual process crash/
partial-retry/cancel cases pass under current12. Diagnostic report SHA
`7c1ad031143a99f7ce62c8042454143af1c85880a63ec824e713055ea7ccde49`
and both exact logs stay under `.scratch/dbj-007/`. Proposed one-line scratch patch
SHA `3a9e9f13b95c760619d6ba633b38272e5b30e4e8363456ee0d5e7b2e86637249`
changes file SHA `54cd9afecd88c1fb70c39496afa753e735e15b5c952b474725dda75d87bdd542`
to `6737e5c591b13ad4288967609e7bb26a1579924e13c8b21c7a2340791b1e7cc4`.
It is not applied during the frozen run. Keep the recovery fixture's own bootstrap
monkeypatch, historical7/8 migration tests and all current12/lineage safety intact;
rerun the corrected actual module only after gate1stops. No implementation guard
is weakened to make this stale caller pass.

Strict attempt1 finishes with exit1:22failed,13187passed,11setup errors,
52deselected2493.68s. Exact log SHA
`f91cd8f118e9e08162288df18612dcce56cf652b40f7202c2f00334d62775371`;
completion record SHA `d8ab7e2bb14ac19ac37ceafa0def79a4029e2ac492e34fac7d32a7c984353419`.
All1187inputs match the original manifest through completion. Later build,
installation and web steps are not reached and cannot count as passed.

All failures are diagnosed against the unchanged actual files. Besides the one
missing documentation row and eleven stale recovery calls above:

- Five container-helper rendering failures are an obsolete nine-source fixture;
  production correctly requires the tenth independently captured authority guard.
  Actual diagnostic5failed/19passed1.79s; one explicit source-map entry retains all
  21original assertion ASTs and nine old mappings, adding a missing-guard negative
  case. Candidate overlay25passed2.45s, types/lint/format pass. Report SHA
  `a9bcc42376dd22e3317b50b0d3ef26052b6cc74aeec3565933393ba1b4bcce89`.
- Six real signal cases lose the owned private constructor context in their child
  driver and refuse before readiness. Actual diagnostic6failed/4passed11.16s;
  isolated validation confirms HFCFG005 without any production lookup/listener/SQL/
  archive access. One explicit argument preserves all actual SIGTERM/drain/join/
  socket/activation assertions. Report SHA
  `b63823836d4b1e7b3f21e438fcdc4770857159364ea8d9f34f0957f22e716f24`.
- Six auth-lifecycle cases share a test shim that omits the new explicit
  `authority_selection_file` keyword. Actual diagnostic6failed/81passed5.78s;
  forwarding the same typed keyword retains all29assertion ASTs, actual validator,
  TLS/auth and lifecycle injections. Candidate overlay87passed14.31s and static
  checks pass. Report SHA
  `dc20d9102ba7306157a8c188f623b6ab700d1d85dac54932059a243779bdb939`.
- Four UI asset/config cases reconstruct a serialized owned model without its
  intentionally nonserialized private context. Actual diagnostic4failed/56passed
  12.64s. Pass the trusted fixture path explicitly to positive and negative
  validations and separately into the real4096-member/32-FD subprocess. All limits,
  expected errors and assertions remain; candidate60passed6.61s and explicit types/
  lint pass. Direct scratch-path lint first reports84existing path-policy issues;
  actual test-filename lint passes without suppressions. Report SHA
  `427afa6bc310633eb7a72dccd3510365160ade80d86461c27aedc4e046159ae2`,
  successor validation SHA
  `5d658ce3e7a8a20430947dd63d2d13081c590d75162a98f1676fa7bf151ff790`.

Root applies exact reviewed patches only after observing gate exit1 and verifying
unchanged inputs. First integration proof SHA
`94350114546ecdf46e4d82adb3b3927919f33ea02b657df9fc2197754be59514`;
remaining proof SHA `92ccadcbf5ca3a383a76eb64c21db3f7be3a711de41671b22caa209ea40b88b5`.
Actual corrected files pass134cases62.85s and95cases15.32s in
`gate1-first-corrections-tests-attempt-1.log` and
`gate1-remaining-corrections-tests-attempt-1.log`. Full source/test/script and
whole-repository format/lint pass; normal types0errors/30baseline suppressions/
77warnings, explicit six changed test modules0errors, docs222human/34helpers pass.
No production source, guard, wire grammar, schema or accepted assertion is weakened.

Exact correction-scope proof SHA
`892801ecb51927e547f94d671bf18338300c6d635ec190a3df4df830ad0c62b7`
limits the difference to one human summary row and six test files. All201production
modules, generated wire and other human inputs remain byte-identical. Final human
correction3 SHA `922fae83b530392c35d5ac5ee67837d0af1c626a8dea671c8aada4ec24dde0d2`
reviews the row,18current page hashes,974local links/anchors and15parser forms.
Updated21page package dispositions SHA
`5f4a6d3da58a70ff9d63510d6ee45a83aa657721b9b99f2d0b544cb20a411389`
preserves all predecessors. The exact final56runtime proof remains valid unchanged;
it is not repeated for documentation/test-only fixes. Freeze a new manifest and
rerun the whole strict gate; this focused correction does not accept DBJ007.

Corrected strict attempt2 starts with the same explicit owned tool/environment
command recorded above, changing only the output log to
`.scratch/dbj-007/package-gate-attempt-2.log`. Its1187input manifest SHA is
`1d754f7890b07dd5ed6c2258ad6b3a5ab6bddd4d83553c55ac2a711d0309f7f1`;
gate session48703 is running. Keep every non-agent-record input frozen. All
first-attempt results and independent candidate/actual-file evidence remain.
Acceptance still requires the complete strict web/build gate, unchanged-input
verification and actual tested-wheel retention; DBJ008+ remains unread.

## Completion evidence

Accepted2026-11-12 as a source/owned-fixture package, delivered in this local commit
after strict gate2 exits0. Its exact command is the gate1 command above with only
the output filename changed to `package-gate-attempt-2.log`. Log SHA
`ee34a4bbdd6f431abcc4dc4d7c6338433592bbf0f3f73afb20f784523ad0503c`.
Final gate results:13221backend tests/52opt-ins deselected2486.81s;
4536web unit19.29s/4907combined85.68s;278generated transport definitions;
23auth-sandbox and19functional-metadata tests without skips;16sandboxed built
Chromium47.4s;actual200%zoom/320CSS;real HTTP/API React read and owned indexed,
durable reconnect, retry/cancel/restart Caddy/Basic/SQLite workflows;three locked
base/server/server+MCP wheel profiles;16installed-wheel smoke52.05s. Full lock,
build, format, lint, types and documentation checks pass. No required source check
is waived. Exact final verification SHA
`77593f99bdab5c7b659091d68b8c94e454850fab9b275f94c139fb03a209e4d5`.

All1187frozen inputs rehash unchanged against manifest
`1d754f7890b07dd5ed6c2258ad6b3a5ab6bddd4d83553c55ac2a711d0309f7f1`.
Actual tested wheel
`.scratch/dbj-007/schema12-wheel-from-gate2/hfcache-0.3.4-py3-none-any.whl` SHA
`92ee301bbe3f8ed0a10e2079b54ed705643ad4ea57578b653e539596bf27d98e`
contains201exact source-module matches; retained provenance SHA
`2ccd6a60b3158e43ec8207374fc5681ad545802190f95478a57eab1893ff69ab`.
Native11 checksum7e6af…fb5 and12checksumf850…cb59 are final; first ten accepted
checksums and archive/controller/original owner lineage remain preserved. A first
additional bookkeeping writer incorrectly requested nonexistent `Migration.version`
and raised before writing; corrected proof uses actual one-based tuple ordering.
`gate2-verification-writer-attempt-1.json` preserves that failure; no input, gate or
retained artifact changed. All earlier failed gates/drills/diagnostics remain.

Human delivery creates the task-oriented authority runbook and updates product/
operator/developer contracts, ADR168 and INV025. Final21page dispositions retain
history, original recovery, consumer guarantees and the fourteen-tool boundary;
18page independent review verifies974links/anchors and15actual parser forms.
Root's strict durable-format/native-lineage review and actual predecessor-script/
schema10-wheel refusal/guarded forward migration drills remain distinct proofs.
The selector records no current task after acceptance; only DBJ008 becomes eligible.
Stage2 remains active, DBJ008–010 are still required and stages3–5 remain draft.

Installed/live qualification is **blocked and unperformed**, outside this authorized
source scope. Prerequisites are a separately authorized maintenance window; matched
clean release/helper artifacts; approved protected credentials and distinct worker
key/read custody; original root/service locks; actual nondelegated cgroup/cohort,
UID/GID/group-read/worker-filesystem/SELinux/NFS qualification; disabled old timers
and fully drained owners/descendants; reviewed root/service/root backup/import/
verification and same-lineage restore/downgrade handoff. No source fixture supplies
those installed proofs. Existing installers conservatively refuse selected release
switches; later forward rollout needs a separately qualified operator handoff.
Preserve newer-graph/attempt/uncertain-outcome holds and every original image/history;
automatic release is limited to the documented complete equal graph plus queued
no-attempt scope. Imported schedules and their protected deployment gate stay
disabled pending separate authorization. No push, publication, deployment,
production-data access, NAS/mount/security change or existing-archive initialization
occurred. The retained dirty-source build is local validation, not a published release.
