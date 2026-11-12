# DBJ-006: Implement safe job recovery, retry and schedules

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-005](dbj-005-progress-events.md) |
| Owner | Codex, authorized stage-2 execution |

## Outcome

Recover supported interrupted work on the server without falsely replaying uncertain effects.

## Required context

DBJ-004/005; existing transaction journals/publication/reference routines; `docs/recovery.md`, job recovery and schedule/host contracts; migration-and-recovery crash matrix.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement the prepared-publication and SQL-finalization bridge using exact target/publication/manifest/reference evidence. Retain existing filesystem checkpoints where they prove external effects.
2. Reconcile startup/worker loss into completed bookkeeping, a safe new attempt or scoped Needs attention. Unknown effects cannot be guessed away; timeout/lease expiry cannot fence storage.
3. Add bounded retries for explicitly idempotent failures and Retry failed items with original resolved SHA. A new latest-ref sync is a separate user intention.
4. Implement queued cancellation and only proven cooperative running cancellation boundaries; report cancellation requested until the worker is actually stopped/safe.
5. Store schedules as desired state with due-run uniqueness, explicit time zone, DST/misfire policy and pause state. Initial imports remain disabled; no duplicate systemd/application schedules.
6. Keep maintenance/host effects classified by actual evidence. Do not infer helper installation or deletion rollback from a failed API response.

## Acceptance criteria

- Every crash-matrix window has a deterministic safe recovery outcome or explicit scoped hold.
- Retry cannot change the intended revision, expand scope or launch a second unfenced publisher.
- Cancellation never claims termination before proof.
- Schedule restart/misfire/DST behavior does not duplicate an intended firing or enable previously disabled calendars.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update jobs/operations/recovery/scheduling task guides with supported retry and cancellation behavior. Retain exceptional ambiguity procedures in linked advanced sections and supersede obsolete non-resuming rules explicitly.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

The procedures below are required. Result/evidence columns record current execution;
the notes retain real file paths, exact commands and failed attempts.
Use real SQLite/process/storage boundaries where the procedure requires them; mocks
do not prove those properties. Full details are in the
[testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Required procedure | Result | Evidence |
| --- | --- | --- | --- |
| Unit | Test recovery/cancel/retry state machines and deterministic scheduler/DST/misfire calculations. | pass | Strict gate2 and the owned/root state-machine, scheduler/DST/misfire and wire cohorts below. |
| Integration | Inject process crashes at publication/admission checkpoints; restart and prove exact effect adoption or preservation, not blind replay. | pass in owned source fixtures | Actual first-transfer/prepared/publishing/committed loss holds, complete artifact adoption, stopped cancellation, prior-owner exclusion and schema8→10 drill below. |
| Functional | Use real fixture jobs to exercise retry, queued cancellation, controller restart and disabled imported schedules through public interfaces. | pass in owned source fixtures | Caddy fullscope attempt4 and strict-gate repeat at both prefixes, actual native/public/CLI fixture; no installed or production claim. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | pass | 221 human documents/34 helpers;20-page reasoned disposition, example/link/heading checks and exact source snapshot below; no removals. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | pass | Strict gate2 exits0; all1139 frozen inputs unchanged; exact results and hashes in Completion evidence. Failed gate1 remains retained. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated on clean main `acb98574c76f74fdea0938128d8d5ba25450c77f` after DBJ005
completed strict gate4 and local commit. The existing selector points here. Only
DBJ006 is loaded; DBJ007+ remains unread and stages3–5 remain draft. Root is sole
primary writer. Three read-only inventories inspect owner-stop/publication/retry,
native scheduler semantics and public client/CLI/functional seams against the
actual accepted source. Supporting contracts/ADRs and crash matrix load
progressively; root finalizes contracts and isolated file ownership before source
implementation. Canonical status/evidence stays here; scratch coordination remains
outside versioned documentation.

Scope is proven safe recovery/publication bookkeeping, frozen-SHA bounded retries,
truthful queued/cooperative cancellation and durable desired schedules with due-run
uniqueness/timezone/DST/misfire semantics. Timeout never fences storage; uncertain
effects retain scoped holds. No guessed host/helper effect or legacy success. An
unattempted cancelled job can legitimately have no original domain Envelope; new
observation must expose its real compact outcome without fabricating one. Imported
schedules remain disabled pending a separately authorized operator transition.
Preserve global archive exclusion, SQL-free typed workers, stage1 reads and the
fourteen read-only MCP tools. No new runtime dependency or live/protected host work.

Retained accepted schema8 wheel from DBJ005:
`.scratch/dbj-005/schema8-wheel-from-gate4/hfcache-0.3.4-py3-none-any.whl`,
SHA256 `c9587a5b2635ccabee4dc89dd411bab33e54257f3d4d6e567a06f41919977af6`.
All175 Python module bytes match accepted `acb9857`; separate accepted-commit proof
`.scratch/dbj-005/schema8-wheel-from-gate4/accepted-commit.json`, SHA256
`1222e92c9d6f96e98ea74ecb9e6b6e0a90e7baeabe9a3b1a886bfd48ecfec36b`.
Preserve this provenance and every predecessor/failed attempt. Next concrete action:
complete current-seam/contract inventories, record exact recovery/scheduler choices
and change human contracts with implementation, then validate the owned real
SQLite/process/crash/public-interface journeys and strict web/build gate.

Initial read-only inventories are complete:

- `.scratch/dbj-006/recovery-seams-review.json`, SHA256
  `400ed7af898dc3b4739faf246fe52f813c18e4abbebd180d79ce6e9dd89ea823`,
  records 39 source/contract/test hashes, current first-attempt guards, prepared
  checkpoint reuse, ten recovery windows and real-process tests still required.
- `.scratch/dbj-006/schema-compat-schedule-inventory.json`, SHA256
  `4be1e1990c5a1d67b5fc5241674c8d4f4e13b186052afe6dc91efbc777a07ef9`,
  records desired schedule/native due admission, host separation and deterministic
  DST/misfire/disabled-import tests still required.
- `.scratch/dbj-006/public-seam-inventory-verify-client.md`, SHA256
  `dd72a7191259732246e018fbe6800c30b532879fb9f1ef270c3999b17fae7e41`,
  records typed action/outcome/client boundaries and public functional tests still
  required. An empty tooling context call and guessed missing-path reads supply
  no implementation/runtime evidence and remain in its notes.

Reviewed INV025, TX/FS19/FS18, ADR168, AD14, decision104 and systemd scheduling,
plus progressive Jobs/recovery/operations contracts and publication crash matrix.
Amended human Jobs, ADR168, scheduling ADR and INV025 before implementation:
at most three sealed attempts, frozen unfinished selection/full operational
fingerprint, exact stopped/fenced owner plus artifact bridge, separate aggregate
versus whole/partial original results, linked historical pinned retries and real
schedule-principal delegation/default-closed qualification. Legacy recovery-age,
unknown-artifact and protected-effect requirements remain; no generic zero-age
recovery or deployment-fencing assertion follows. Fresh private peers require
explicit recovery/progress version1; original report/ACK bytes remain unchanged.

Isolated writers are based on accepted `acb9857`:
`.scratch/dbj-006-recovery` owns appended migration9, bounded recovery/controller/
worker/private protocol/models and matching native/process tests;
`.scratch/dbj-006-scheduler` owns migration10, schedule models/resources/runner and
matching SQLite/process/DST tests; `.scratch/dbj-006-transport` owns public action/
schedule APIs, Python/CLI/browser adapters and real public functional fixture.
Root owns shared JobState/admission/actions, migration registration/budgets,
wire/corpus/golden integration, human documentation and final gate. Each has its
own ordinary private venv; no shared-venv symlink or primary uv mutation is allowed.
Support-only copies are excluded from delivery. Exact assignments and mutable
coordination live in `.scratch/dbj-006/implementation-plan.md` and owner records.

Frozen early sources integrated by exact SHA: action models
`c07c7b906e027dca3af088bdde629de42a00c07cc4101023c08040f84fddac84`;
recovery models `6aba86d39be0b487dcaaed18fa05b9625516d6aec09219c3c1854190723edebb`;
schedule models `b2aa80dd26c3dad7c8a7035ff094ef218e4b7cf3a590392e1b238db653cb35ad`.
Preliminary model refinements moved OS timezone availability out of pure wire DTOs
into save/runner qualification, tightened original-attempt item/scope binding, and
added each attempt's own frozen fingerprint for partial-result validation. No
existing frozen intent bytes change. Native schemas and adapters remain in progress.

Early root lint attempt1 records six diagnostics in
`.scratch/dbj-006/early-model-lint-attempt-1.log`: four root data-capture style
findings corrected using the existing MAX_JOB_ITEMS and explicit error messages,
plus two schedule-model import annotations returned to its owner. Root/action/
recovery-model lint attempt2 passes in
`.scratch/dbj-006/early-owned-model-lint-attempt-2.log`. Owner-focused checks and
their initial failures remain provisional in their delivery logs; none replaces
real integrated migration/process/public/gate acceptance. Current next work is
complete atomic historical/scheduled admission and action DAO integration while
isolated owners finish their declared packages. DBJ007+ remains unread.

Integration checkpoint (DBJ006 remains in progress): appended native migrations9
and10 are registered; existing migrations1–8 are unchanged. Migration9 SQL digest
is `8a82791753487cd2c0964b3f1e596eea1efaa1f1a20069ddc65a361c47312f76`;
migration10 SQL digest is
`b77804aa291b388e0c7f129b3d636de97e6aea6819af5c1790e9db50f5e8488b`.
Earlier owner schema/model candidates and failed attempts remain retained, without
being promoted to accepted migration identities. Runtime sources now include
immutable unfinished-attempt selection, native retry lineage and historical pins,
atomic principal-scoped cancellation/retry binding, due admission/cursor sealing,
aggregate outcomes and separate whole-job/per-attempt original results. Imported
schedules and the constructor-only scheduler qualification remain closed.

Root integrated the recovery production patch `7590df89075db2b7ffc45cda9b6030e8695c7d2836db97d690603773e99c8eda`,
scheduler production patch `fb0433d09712a04144334ec1dc6dd5b274373203e72edfbd2d48e402345b4e2a`,
and Python public deltas1–4 (final delta
`6567899b6fa69a7be0ef494cc0d2366d7f63ec46e5a363427ccb4e59bb512b67`).
Recovery's manual-binding qualification delta is
`458547042202e6cfd15c45e96f8abd60bcc145d0a4781afd42824298f0bf381f`.
Its frozen12-file test patch is
`5e852e2ddc8b6068daae4006fe96d77aed0c2a922189b3f72fbdc7e92ebc3873`,
followed by actual publication-before-cancellation race delta
`8bf462bc7f569e146b0194e475b22863e067d0d174ed1f5f5164a07e13cac7b0`.
The eight-file schedule test patch is
`5404cc4239d9eb4a4d4b7367fbf6bb113c83a9fd3f739cc2c2077a7b6354e9d3`.
Exact paths, base/after hashes and owner log manifests are retained under the
three private worktrees' `.scratch` delivery directories. Root repeats integrated
validation; owner runs are provisional evidence, not the final package gate.

Owner checks include recovery256 passed/166.65s, then113 passed/71.07s against
actual migrations9+10/full usage, strengthened process/fingerprint10 passed/31.14s,
IPC26 passed/11.20s and publication-before-cancellation1 passed/5.72s; schedule69
passed/23.23s includes actual SIGKILL before commit and after FULL commit before
ACK/reopen. Python public245 passed/6 excluded/12.47s precedes final integration.
Their earlier calendar expectation, fixture, style/type and protocol refinements
remain in owner evidence manifests. These runs do not establish a production
fence, live schedule transition, migration cutover or final strict acceptance.

Root `uv run --locked --extra server --extra mcp pytest -q
tests/unit/test_read_database.py` passed80/2.84s, including required-result native
transaction rollback and healthy owner continuation. Full-usage admission now
charges all recovery/schedule families and prospective metadata inside the same
native unit. Root integrated TCP/native/client cohort attempt1 records122 passed,
2 failed/21.01s in `.scratch/dbj-006/root-native-transport-attempt-1.log`: queued
cancellation commits correctly, but absent-original `/result` returns503 rather
than409; diagnosis/fix is pending. Root types attempt2 reports14 errors confined
to the public owner's new test annotations/exception narrowing/mock handlers;
owner correction is pending. Root lint attempt2 reports import ordering and query
branch count, corrected by ordered imports and a small typed schedule-query helper.

Browser preliminary three-file adapter patch
`1ee4366fe6a1dad29d66e5c1a2497e5f9e83d3232d92d70b41a0af07b9911900`
is integrated with generated-type and functional checks explicitly pending. Eight
new pure semantic ports and independent SHA256 vectors passed43 tests/673ms in
the owner worktree. Root attempt1 found a circular import during module loading;
root moved the existing timestamp comparison unchanged into a shared leaf module.
Root attempt2 then passed43/357ms. Both logs remain under `.scratch/dbj-006/`.
Reviewed source/hook/context pins are explicit in
`.scratch/dbj-006/reviewed-wire-source-pins.json`; IR generation, corpus/goldens,
actual public recovery/browser fixture, predecessor-wheel refusal, human contracts
and full strict web/build gate remain pending. Next eligible task remains DBJ006;
DBJ007+ remains unread.

Second integration checkpoint: queued cancellation's absent-original regression
is corrected by recovery delta
`7818890d13f1e72f4a1ab048bb913c2e4fccab4079d4af8546bce70b9add26c5`.
The same TCP/native/client command now passes124/20.70s in
`.scratch/dbj-006/root-native-transport-attempt-2.log`. The independent public
owner reruns all13 new actual TCP cases successfully/29.76s after preserving its
first11-pass/2-known-failure attempt. Owner review also found a cancellation
window after a proven safe stopped retry but before another claim: the latch
could strand a nonterminal job. A native proof-bound inactive completion path and
joined/physical/unknown-effect tests are in progress; migration9's earlier digest
above is therefore a retained candidate, not a final accepted identity.

Final scheduler core delta
`0c40348e9dd0154615cb7b6756aa12f0a2cc088260402c6a95a32fdc7dc3dd2e`
is integrated, including independently admitted manual intent in either
coalescing order and actual full global-byte capacity tests. Owner77 passed/22.25s
plus6 affected/4.38s; root's11-family integrated recovery/scheduler command passes
116/45.66s in `.scratch/dbj-006/root-recovery-schedule-attempt-1.log`.
Root action-capacity review adds a native no-write capacity result so pressure
returns HFAPI005 instead of unsafe HFAPI023. New real SQLite tests cover binding/
byte pressure, bound-key observation, concurrent keys with one cancellation event,
and failure after all tentative writes before COMMIT:4 passed/1.80s in
`.scratch/dbj-006/root-actions-attempt-1.log`.

Independent source corpus contains931 serialized originals across278 definitions
and112 route modes, plus2000 original-model refusals. Python wire cohort attempt1
passed131/failed5 (missing original AttemptState alias); attempt2 failed collection
because root's alias edit was misindented. Root corrected both and attempt3 passes
136/30.36s. Generator attempt1 refused the new unaudited minute regex; explicit
review of the identical ASCII grammar permits attempt2, generating278 precise
decoders. No generic pattern/model escape was added. Six new format goldens and
one extended outcome golden are recorded in
`.scratch/dbj-006/golden-format-changes.json`; predecessor outcome bytes/hash are
preserved. Golden attempt1 passed256/failed1 because SQL JSON used the archive
file decoder; actual JSON-mode decoding then passes257/3.05s. Combined schema/
corpus265 passes/25.28s. Root types attempt3 exposed three fixture return/decoder
type errors; correct JobModel typing/JSON boundary gives full types attempt4=0.

Browser tests-only delivery
`942b5efb08be17990f56beb549e7e29e9b4e4b84348c4fb04d38c8f1710e4ce4`
and Python test-typing delta5
`4ab39048e4b2969da8abda50f9abce659ebceb38b6afad68b5d5a741bdd5346f`
are integrated. Root browser attempts1/2 exposed stale nullable-summary fixtures
and a real event-port ambiguity: recovery and attempt payloads both have action.
Using the unique closed worker_role discriminator matches Python's exact type
check; expanded attempt3 passes116/1.24s. Full unit attempt1 passes4530/fails2
because the independent coverage count/path/query fixtures omitted the new models/
IDs. Updating that hand-authored inventory gives2936 original-model checks/5.20s;
the final full unit gate remains pending. Evidence stays in root logs and
`web/.artifacts/unit-lYqkkP/`; no acceptance is inferred from a failed runner.

All-route security inventory now explicitly covers84 methods (83 without docs),
including cancellation/retry/outcome/attempt result and Basic schedule PUT/DELETE.
Its first run47 passes/2 stale-count failures; corrected inventory/doc tables pass
49/25.39s. Related actual TCP/adversarial roles pass188/39.51s. Human task guides
and API/client/CLI/server/security/schema contracts are updated; offline docs
attempt1 passes221 human documents/33 helpers. Initial root lint/style diagnostics,
unsuccessful patch context matches and guessed missing-path reads are retained as
tooling attempts, not runtime proof. Source fixture/controller/cancellation review,
new built public recovery helper, final predecessor drill and strict gate remain
pending. DBJ006 is not accepted; DBJ007+ remains unread.

Third integration checkpoint: final recovery correction patch
`4cac55b7145eee981bc19ad5a549f04b394ba7ff773aa93d532f1ca5f441b485`
is integrated; six-file manifest
`6eb9316ad1cbbeed34ab4a1e80eb96f91ca66d98456bc7675e94a7c1775db23a`.
Migration9 source is now
`0458cf2bdb8177a7aa7ac19ee29baeb441a9411d34618966f4bf972ce23930ed`,
SQL checksum `e80e9f67567826e7cebec1d735ad73b66789f937e9944f33659a2d4002d249a2`;
first8 and migration10 remain unchanged. The earlier broad absent-original409
candidate is revoked: a retained legacy cancelled label without native proof
must still refuse503/HFAPI023. New queued cancellation requires exact native
action/event/terminal-time evidence; reconciled absent originals retain their
distinct409 behavior. Owner's correcting regression first failed1/passed78,
then the narrow legacy/queued/reconciled checks pass3/1.91s. Immutable inactive
completion sources require exact joined or reconciled safe stopped proof, current
execution and no active archive owner. Unknown/critical effects stay held.
Owner95 passes/79.54s, actual idle-daemon partial cancellation1/14.80s and final
broader process/IPC compatibility220/136.99s. Root's final eight-family recovery/
action/observation/native API/scheduler subset passes86/66.47s. Actual prepared,
publishing and committed SIGKILL windows retain bytes and hold; complete
before-outcome artifacts adopt separate aggregate evidence. A further actual
first-transfer abrupt-loss case is pending, without a production/schema change.

Actual retained schema8-wheel→10/extended-JSON drill passes12 checks and all three
isolated children exit0. Evidence
`.scratch/dbj-006/schema8-refusal/format-compatibility-20261112T085039Z-9c7cd1d7/evidence.json`,
SHA256 `805b024834abd4bb3b14c1fcc259fafee30ea2765320f3ee046c44be5fd4e8a7`;
artifact manifest SHA256
`d56bef098a76402d9bfd446e7ca986cf3013a9b59573360e93d2290426a589e7`
verifies15 retained files. All75 tables, complete schema and identity PRAGMAs
remain logically identical before/after predecessor refusal and current reopen,
digest `a731a9aa500a05a62350ada535ea4f95292346035b9e76af7e161643b313496c`.
Actual wheel imports/provenance are asserted. Schema8 refuses HFAPI023/domain20;
its old JobEvent fixture remains readable, while the extended summary field
refuses. Current job identity, paused/unclaimed execution/epochs and controller
remain intact. No archive directory is created. Python3.14.6/SQLite3.53.1.
Deployment rollback documentation records this local unpublished predecessor
limit; it does not claim a published/installed cutover or restore proof.

Actual native public fixture package
`a7ab8efe841a205b8db8c12df99001f05e8f4ab8c9ed90cd9b946ee0130cdc05`
is integrated. Its original native4-case journey passed63.95s in the owner and
46.55s in primary. Actual Caddy attempt1 exposed a fixture Basic dispatch bug:
the protected record reader rejected a16384-byte maximum above its8192 limit.
Owner reproduced actual Basic-admitted execution red1/2.93s, corrected it with
the exported constant and added genuine Basic execution. Delta
`15a7c4dd0561a48dfb80b6dcebb54a85d1d18f28443fa066ae14f0aa9bac54a5`
gives owner5/46.12s and root5/44.37s. Caddy attempt1 correctly failed closure:
worker/API1, no forced kill; no acceptance or timeout excuse follows.

Caddy attempt2 completed the real job/cancel/retry/original-result paths but
failed fixture API rebind with EADDRINUSE after persistent upstream connections.
Its metadata owners closed, but absent normal shutdown ACK/API-15 correctly
failed acceptance. Actual persistent-connection regression red1/2.79s then
green1/3.81s supports fixture-only initial listener SO_REUSEADDR and bounded
control-error handling. Delta
`bdddebf9a54b4099b8b2e5ddd4a26b652a034f5ef2b9bd33372b1c4e25cc4440`
is integrated. A prior fixture restart also exposed an archive-only synthetic
mount table missing the local controller entry; failed cleanup required exact
owned-process forced cleanup. Owner preserves identity proof in
`.scratch/dbj-006-functional/.scratch/orphan-cleanup-attempt-4.json`, without
acceptance, and adds actual partial-constructor/reopen failure cleanup tests.
No owned fixture process from that failure remains.

Caddy probe3 passes both prefixes with all5 workers/API/Caddy0, browser absent,
no killing, exact3Sync/2cancel/1retry POSTs, ordinary Schedule CAS and restart,
original attempt domain exit30 and distinct compact/child outcomes. Its evidence
`.scratch/dbj-006-transport/.scratch/web-read-fixture-8p76rddf/result.json`
SHA256 `bdaed652abdddc366dd3907a721bb4b85836ecf559796a320d2fcbd9957c752d`
is explicitly partial: independent review found it had not seeded actual imported
schedule provenance. Source predicate waits now use bounded30s after measured
three-attempt prefix duration7.255s; this does not relabel the Basic bug.
Native imported-state/public GET proof delta
`892fa044973577c08d7b4edb623aef7a91e8f910d70df3045af6a1d12057bf35`
is integrated: actual protected Basic actor imports exact inert text/digest,
definitionNone, fixed resource and private expected descriptor; public GET/list
survives restart with gate closed/zero decisions. Owner exact six cases pass51.71s.
Final browser imported-state proof remains pending. Independent client review
also found that authentication method must join class/subject attribution for
new durable own-key/receipt adapters; the client owner is correcting it with an
explicit immutable constructor profile and valid colliding-subject negatives.

The new seven-file helper/browser harness patch
`0295378604cc1cbc9b9d51eeb2d2ca944a35c8f7861e1c7c68aab86be22741fe`
is integrated. Strict-gate preflight/order, script help/catalog and Node TS scopes
include it. Root lifecycle/gate refusal146 passes/5.86s, source-model/help/docs170
passes/27.61s, complete routes/contracts90 passes/33.22s, full web unit4532
passes/21.38s, whole types/lint/format are green. The first all-format check found
only root's new route layout; explicit formatting/regeneration corrects it.
Current audited export and278-decoder checks pass; docs cover221 human pages and
34 helpers. Final method-profile/browser/import corrections, actual transfer-loss
case, final human dispositions/matrix and strict frozen web/build gate remain
pending. DBJ006 stays in progress, DBJ007+ unread, stages3–5 draft.

Frozen-input gate checkpoint: final browser/helper correction
`9013e1683ab8f595ccd4162d0202f222341901c2d68f2744ff19ddc5f2e5ea4a`
and manifest `5fecf13ae29b3060addd8769fd712925edf47adfc3fcbd748a09c359d7188cc6`
are integrated. New own-principal adapters require an explicit immutable method
profile before transmission and bind method/class/subject; historical cross-job
reads and cancellation target attribution remain distinct. Valid Basic/bearer
subject-collision and missing-profile zero-request vectors pass. Root final101
browser tests pass1.84s and lifecycle/gate146 pass5.23s; whole Python/Node types,
lint and formatting pass. Static independent review hashes match final client
`5f8e9778b9bbee8b63e0899638171bd53c6f5277e23de4a898ae8f76c6f58a01`
and bindings `abfbcc2976dce5f781a7f46c37dafae651c20317fb203e6accde04f554ab6430`,
with no further concrete finding within that bounded review.

Final Caddy attempt4 passes complete required scope at root and `/management`:
`.scratch/dbj-006-transport/.scratch/web-read-fixture-h8kzmc4l/result.json`,
SHA256 `fe63df2ce3c56f91fd945551f5a0b92c450bba44d86ff7a8d2080b27a96687b3`.
Root independently verifies source_acceptance=true, installed/production=false,
both profiles passed and short runtime removed. Browser durations32.371s/27.213s;
each profile proves exact imported text/UTF8 digest/definitionNone before and
after actual DB/API/controller restart, gate false/zero decisions, all5workers0,
API/Caddy0, browser absent/no killing, exact3Sync/2cancel/1retry POSTs and2PUT/1DELETE.
Fresh CLI observes real compact/child outcomes and retained partial original
exit30. Owner's manifest retains137 logs, prior deliveries, two failed Caddy runs,
partial probe3 and full probe4. Root exact imported/native functional+state cohort
passes12/69.24s; latest actual first-transfer SIGKILL1/10.69s preserves bytes and
zero originals with hold. Its test-only delta
`bce9f24ab7c01d5c2235e50d667ec1ef7aebc4020702acc2524e2ae72bd08204`
is integrated. No production/schema change follows the successful format drill.

Final recovery owner handoff
`.scratch/dbj-006-recovery/.scratch/final-handoff.json`, SHA256
`c2ce8a76bb385999ee4bf7dd2b4bdb143cf8f141d25850ef4a170173725c511e`,
preserves122 logs and all rejected candidates. Independent contract/crash/page
successor review SHA256
`05e49979aab854b049aed9afa712e1fa8ee0709866b2665a11df837a8b8369a7`
maps all eight publication/admission windows to actual tests with precise limits.
Root final20-page disposition/byte snapshot is
`.scratch/dbj-006/human-doc-dispositions-final-inputs.json`, SHA256
`4305cef5b6a5e291d2e92387a79fcc8b8ab4282b0f24295822f2be415f8a8165`.
Updated task-oriented Jobs/API/client/CLI/recovery/operations/server/security/
schemas/development/script catalog/INV025/ADRs, the observed local rollback rule
and Unreleased compatibility. Retained architecture, configuration, stage1
operations and legacy recovery with reasoned boundaries. No human guide, history,
licensing, provenance or legacy recovery requirement is removed.

Strict gate attempt1 is running against1139 frozen inputs, manifest
`.scratch/dbj-006/gate-inputs-attempt-1.json`, SHA256
`32901de2952680e0ef3c607523e24a753caface84ec7a0a0f2c9d9014c45d45f`.
Rehash confirms unchanged. Exact invocation:

```bash
rtk proxy env HFCACHE_WEB_INDEXED_CADDY=/home/tyler/Projects/hfcache/.scratch/web-005-offline-inputs-6q_nipjw/caddy HFCACHE_WEB_INDEXED_CERTUTIL=/home/tyler/Projects/hfcache/.scratch/dbr-008/functional-nss-tools-1/usr/bin/certutil HFCACHE_WEB_INDEXED_RUNTIME_PARENT=/home/tyler/Projects/hfcache/.scratch/dbj-006 PLAYWRIGHT_BROWSERS_PATH=/home/tyler/Projects/hfcache/web/.cache/ms-playwright scripts/check.sh --require-web --with-build > .scratch/dbj-006/package-gate-attempt-1.log 2>&1
```

Initial lock/sync, audited export, format, lint, types and221-human-page/34-helper
docs checks pass; backend collection selects12,943 tests, excluding the unchanged52
explicit live/NFS/build opt-ins. Final full tests, build/installations, strict web
and real public fixtures plus separate wheel smoke remain running/pending. No
package acceptance/commit or selector advance yet. Do not change frozen source
while the gate runs; agent evidence remains mutable and excluded from that source
manifest. DBJ007+ remains unread.

Gate attempt1 exits1 after12,940 passed,3 failed,52 deselected/2080.63s. Its frozen
1139 inputs verify unchanged. Log SHA256
`f245c7609914551f2c78b856c1641b924f7246e40637e9ee07c2fa8789fbee12`;
structured failure record `.scratch/dbj-006/gate-attempt-1-failure.json` retains
the failed stage and required build/install/web/functional/wheel stages not yet
run. Two failures are the rest-alone/rest-and-mcp acceptance fixture's stale
classification of new schedule GET/PUT/DELETE. The API correctly returns403 for
ordinary REST bearers; the independent helper had treated these as ordinary
reads. The third is root's missed encoder inventory assertion,258 versus actual278
definitions. Existing per-value exact-byte and one-byte-under refusal checks stay.

Independent single-file MCP test correction patch
`387b593587a052b6156eeb6590e2769e1f77cfeedddac0e136b1442a199938ed`,
manifest `2f1ebeab1959b2bdc0d9718f18a315172429d97994b0cfb40fa69e0b4ae01cec`,
retains MCP401/body0, explicitly checks schedule GET403/body1 and PUT/DELETE403/
body0. Owner first reproduces2 failed/3 passed9.38s, then all5 pass10.57s with
types/lint/format0 and unchanged exact fourteen-tool registry hashes. Root applies
that correction and encoder count278; all52 correction checks pass11.60s in
`.scratch/dbj-006/gate1-corrections-attempt-1.log`. A repository-wide exact old-count
search finds no other stale258/879/885 code assertions. No runtime, dependency,
contract or human-document input changes.

Attempt2 freezes1139 inputs in `.scratch/dbj-006/gate-inputs-attempt-2.json`, SHA256
`e3d95b9a8b8afcda160faaf4226fb15b7b2661f05fb46c68753fa062b7428267`.
Machine comparison `.scratch/dbj-006/gate2-correction-scope.json` proves only
`tests/unit/test_json_encoding.py` and `tests/unit/test_mcp_acceptance.py` differ
from attempt1. The exact invocation above is repeated with output
`.scratch/dbj-006/package-gate-attempt-2.log`; it is running. The retained format
drill and earlier source-functional proofs still match unchanged runtime inputs,
but acceptance requires this complete strict gate to pass. Continue monitoring;
do not mutate frozen source or activate/read DBJ007 while it runs.

## Completion evidence

Accepted on2026-11-12 as this coherent local commit after the exact strict invocation
above exits0. Final log `.scratch/dbj-006/package-gate-attempt-2.log`, SHA256
`0cfd15f1732ccc839bad350f58e712c4e29b264942a16088c9615f342ff46b0c`.
Backend12943passed/52explicit opt-ins deselected in2075.17s; web4536unit tests
in18.60s and4907combined component tests in82.67s, no required skips;23sandbox
and19functional-metadata checks;278generated definitions;16built Chromium checks
in46.1s and actual200%zoom/320CSS checks pass. Real HTTP/React root/prefix,
indexed Caddy/Basic/SQLite, durable reconnect and new retry/cancel/restart/import
journeys pass. Build, allthree locked wheel installation profiles and separate
16wheel/CLI/catalog smoke tests in57.68s pass. Static format/lint/types and
221human-document/34helper alignment pass. Final1139-input proof
`.scratch/dbj-006/gate2-final-input-verification.json`, SHA256
`f1ca737697eb57f4a0813329f76cea5953e22f309476a54c1600f227e6543bee`,
rehashes unchanged manifest `e3d95b9a8b8afcda160faaf4226fb15b7b2661f05fb46c68753fa062b7428267`.
This manifest identifies the tested source exactly; only agent evidence changes
afterward. The final local commit is recorded in Git and separate wheel proof.

Final fixture audit
`.scratch/dbj-006-transport/.scratch/transport/gate2-fixture-evidence-audit.json`,
SHA256 `5140281294317f1a46ac4e9ab111573459ec704e81bb6c1938eccf89d2c4ff04`,
records allfour real journeys and closure. Read fixture SUMMARY SHA256
`f7fb15ce7f8a01d8a1ad239a56b46d947ddfbdda277897f71278bf7f3517bf34`;
indexed result `8981b54a8b3f4894f0f9033fb2cb8e6ea20d8a719ddd2e06ccca0c9f86fcde2b`;
observer result `25a6f5ce7d08a7e9e8fcb332a193fc266770287be658aa62fd47f7819722a317`;
recovery `.scratch/web-read-fixture-sf2d_052/result.json`, SHA256
`3d73db3371d8ff49125f06b3547946372433e7cd98aa9b2d16dd5e6a60d9bbfd`.
Both recovery prefixes each make3Sync/2Cancel/1Retry/2PUT/1DELETE requests;
fresh CLI, exact partial originals, historical pinned child and imported disabled
state/restart pass. Five workers/API/Caddy exit0, CLI expected outcomes include
the retained partial original's30, browser absent and no forced termination.
Active SQL/metadata/streams/workers end at0; sandbox enabled and TLS bypass false.
Independent final audit
`.scratch/dbj-006-transport/.scratch/transport/gate2-final-evidence-audit.json`,
SHA256 `ae71f0dc29cac62d96198e6e4b7d05e4dd36152882fb2db1b289adf933a46933`,
rechecks final log/artifacts and all186 retained wheel modules; actual process exit0
and frozen-input proof remain attributed to root's direct observations.

Actually tested schema10 wheel retained at
`.scratch/dbj-006/schema10-wheel-from-gate2/hfcache-0.3.4-py3-none-any.whl`,
SHA256 `ad166f7e38e24929d66ec488674b4dac7ff82d510196efc8f9912a1f4a166394`.
All186 Python modules match the tested source. Immutable `provenance.json` SHA256
`d001f35e40ab4ee0c9be5d5756178ff78de74bb25e47fe3d144f1d8e5a643950`
retains reviewed base `acb9857`, gate manifest/log and per-module hashes; a separate
postcommit proof binds the wheel to the accepted commit without rewriting provenance.

Appended migrations9/10 provide proof-bound recovery, at most three frozen-scope
attempts, atomic principal-scoped cancellation/linked pinned retry and durable
desired schedules. First8 checksums and immutable intent/report/ACK bytes remain
preserved. Final SQL checksums are respectively
`e80e9f67567826e7cebec1d735ad73b66789f937e9944f33659a2d4002d249a2` and
`b77804aa291b388e0c7f129b3d636de97e6aea6819af5c1790e9db50f5e8488b`.
Exact publication bookkeeping permits separate aggregate evidence; original domain
Envelopes are never fabricated. Unknown/critical effects retain scoped holds and
fresh fencing/scheduler qualification defaults closed. Actual predecessor8→10
and extended-JSON drill passes12checks/three children exit0 with75-table/schema
identity retained. This source-format refusal/reopen proof does not establish
one-authority cutover, backup restore, deployment or production recovery.

Preserve failed gate1's12940pass/3fail result and SHA256
`f245c7609914551f2c78b856c1641b924f7246e40637e9ee07c2fa8789fbee12`,
the two corrected test-file assertions, revoked broad409 candidate, all owner/root
failed checks, Caddy failures1/2, partial probe3, owned forced-cleanup evidence and
successful full probe4. Historical pending checkpoints above are chronological.
ADR168, INV025, scheduling ADR and the20-page human documentation dispositions
are current; no legacy history, recovery requirement or provenance was removed.

No required DBJ006 source check remains unperformed. Source cutover/backup/restore,
routine UI and integrated acceptance remain subsequent authorized stage2 work.
Stage2 stays active and stages3–5 draft. Delivery is local only; no push/publication,
deployment, production data, existing-archive initialization or NAS/mount/security
change occurred. Imported schedules remain disabled until a separately authorized
operator transition qualifies deployment/credentials/host fencing and proves no
duplicate schedule authority. Prior installed evidence retains its historical scope.
