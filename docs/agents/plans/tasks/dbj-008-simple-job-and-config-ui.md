# DBJ-008: Replace routine original-job and configuration ceremony

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-007](dbj-007-cutover-and-backups.md) |
| Owner | Codex, authorized stage-2 execution |

## Outcome

Expose simple persistent Library/Settings/Jobs workflows backed by the new authority.

## Required context

DBJ-002 through DBJ-007; `web/src/configuration/`, `web/src/operations/`, session/operation registry and history views; generated API/wire contracts and existing attribution notices.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement resource-level library/tag editing with Save/Save and sync, clear conflicts and preserved unsaved edits; remove obsolete normal validation/preview/install steps for database-owned fields.
2. Show server-owned job list/detail/progress and supported Retry/Cancel actions using one public job identity. Refresh/new sessions obtain server history, not a browser execution ledger.
3. Remove durable-localStorage prerequisites and original-handle import from normal submission/reconnect. Keep idempotency/recent-job reconciliation for lost acknowledgements and scoped busy/coalescing responses.
4. Preserve legacy unknown jobs and protected host outcomes in an advanced historical view, with no invented success, inferred replay authorization or gratuitous global block.
5. Update strict generated contracts, session fencing, accessibility and mobile behavior. Retain licensing/attribution for any adapted recovery code that remains.
6. Avoid false certainty: a missing response can show checking server state; a genuine unresolved effect can show Needs attention with one contextual next action.

## Acceptance criteria

- A user can save intent and follow accepted work from a fresh session with local storage disabled.
- Ordinary job/configuration flows never ask users to distinguish receipt, request, domain-run and original-key identities.
- Existing destructive confirmations and permission checks remain effective.
- Legacy data remains inspectable and is never silently treated as a resumable modern job.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Rewrite normal configuration/jobs guides around tasks and outcomes. Consolidate original-request manuals into only the advanced compatibility material still needed; repair links and preserve real safety constraints.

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
| Unit | Test UI stores, resource version conflicts, missing storage, reconnect/late responses and supported action states. | passed | Corrected candidate:4624web unit/5010combined UI, no skips; component phase93.285s including coverage. Both TS programs/strict/auth/metadata pass. Gate3 backend13286passed; final whole gate still required. |
| Integration | Run production UI against real DB-backed configuration/jobs APIs and inspect legacy-history fixtures. | passed | Current candidate: real API32.242s, indexed60.931s, durable observation39.627s, recovery74.871s and six-phase database UI271.108s pass at root/prefix. Native workers/SQLite/TLS/CLI/MCP and all normal closures; source-only result SHA8286c031… below. |
| Functional | Exercise save/sync/close/reopen/retry with localStorage throwing or unavailable, plus keyboard/mobile/zoom/accessibility cases. | passed | Current candidate:16built-browser/no skips46.4s, actual zoom, then all six normal-UI full/reopen/restore database phases pass. Storage-denied Save/Sync/same-job/frozen retry/truthful cancellation/progress/held503/native restore/keyboard/mobile/Axe checks and normal shutdown pass; installed/production false. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed | Independent v3 review:22page dispositions,336/336 historical anchors,1024local targets,18JSON+22shell syntax examples, zero findings. Alignment223human pages/35helpers passes. No operational example executed. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | Strict attempt4 exits0:13286backend/52deselected2571.14s,4624web unit/5010combined/no skips,16built browser, zoom, all five actual API fixtures, three wheel profiles and16wheel smoke52.16s. All1223inputs independently unchanged; exact final evidence below. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated2026-11-12 after DBJ007 source acceptance/local commit
`d4ee5afcb5c3854cbbb5c749b33b571543280aec`, with clean working tree and no competing
selection. DBJ001–007 are completed; the sole existing selector continues stage2.
Only newly eligible DBJ008 is loaded; DBJ009+ stays unread and stages3–5 draft.
Actual schema has twelve checksummed migrations and an explicit selected source
runtime. Strict DBJ007 gate2 passes; its tested schema12wheel SHA
`92ee301bbe3f8ed0a10e2079b54ed705643ad4ea57578b653e539596bf27d98e`
has201source modules bound to the accepted commit, proof SHA
`2baabad0b4aeeda371264ce13a790b62b02ab70183253080c7b5f83457e1d22e`.
Installed qualification/rollout remains separately authorized and unperformed.

Scope is the routine source UI and owned validation: persistent SQL Library and
Settings Save/Save-and-sync, server-owned jobs/discovery/reconnect/actions, truthful
lost acknowledgements and advanced legacy evidence. Browser storage cannot grant
or gate modern execution. Preserve resource conflicts/unsaved edits, late-response/
authentication fences, destructive controls, original protected effect uncertainty,
licensing, fourteen read-only MCP tools, stage1 reads and global archive exclusion.
Protected bootstrap and schedules gain no UI authority. No push/publication,
deployment, production data, live schedule, NAS/mount/security or existing-archive
initialization is authorized.

Root is sole PRIMARY writer. Initial read-only inventories cover Library/Settings
resource editing, durable jobs/observer/action/legacy-registry coupling, and a real
production-built selected SQL/TLS/worker fixture with storage-disabled/reopen/mobile
acceptance. Root reviews affected invariants/ADR indexes and human contracts before
implementation; exact independent file ownership and private worktrees follow the
inventories. Mutable planning is `.scratch/dbj-008/implementation-plan.json`;
this task owns canonical status/evidence. Implementation and owned checks now run
as recorded below; task8 remains unaccepted until all required checks pass.

The three inventories are retained outside versioned docs: Library SHA
`3597033f985230a129ccea564c5eeceaf0ac0d993de2290452cf8c2b376314d8`,
Jobs SHA `da0db1cc5f3d8703f8c1035d995f8b0b392849b8355deeacd5c71c13104e6271`,
functional SHA `10bb46b803648571908b661615a7daa0afcff7646c426f9322948064657ed426`.
Affected INV019/021/025 and ADR147/168 were reviewed/amended before implementation;
API/jobs/schema contracts now specify explicit bootstrap2 authority and guarded
Sync2 saved-version admission. Existing schema1 key hashes and frozen execution
records, all twelve native migrations, worker/credential boundaries and fourteen
MCP tools remain unchanged. The existing coalesced-binding SQL already guards the
complete captured read set; the new constraints normalize to that frozen schema1.

Private source packages import only exact reviewed paths/hashes: Library eleven
new files (tar SHA `9980f80461a04b9e5ccd0bd2acaa8eb15699aa543ead578cede0d92c491795cf`),
Jobs six files (`550c7e7f0376a9c0845f5052050b874ba7827448228ee9fcf25fef84ac1a20e4`),
and functional seven files (`e579c2a9b9c81d59f9b3e2e29b42c4ba59166e5a313752318aa054cdff8a43bf`).
Their manifests retain commands, failed attempts and excluded shared support.
Jobs' first checks used a dependency symlink despite the assigned private-package
environment; independent frozen installation/requalification is required before
accepting that lane. No source symlink or source mutation occurred through it.

Current partial results: root admission/bootstrap140 cases pass26.48s (including
actual TCP root/prefix guarded admission); root modern adapter/resource-client12
cases pass1.42s; Library32unit/4component and Jobs19unit/component pass. Web types
passed after the first contextual/fixture errors. First backend attempt retained
two test-helper errors (117passed); corrected119cases passed9.55s. First full types
check found20errors, including request-union export/model typing and two fixture
override/default signatures; those corrections still need the full recheck.
Ruff/format failures and narrow source-pin review refusal remain in the external
implementation record. None of these partial results is integrated acceptance.

Actual functional attempts1/2 are retained: attempt1 refused an overlong private
Unix runtime path; attempt2 proved selected SQL/TLS startup and normal closure but
failed at the not-yet-integrated Saved Library heading. Shared support2 now contains
the integrated production App/routes/stores (51pinnedfiles, tar SHA
`85a7dfaf189f46bcfe371222af852994a2cc22f1932ce82914d8822a58e6bb90`).
The functional owner is running against those bytes. A read-only review also found
the moved Cached content route missing BFCache reactivation; root corrected it and
an owned navigation regression check is pending. Human guides, format compatibility,
broader integration/accessibility/functional checks and strict final gate remain.

### Current interruption handoff (2026-11-12 19:30UTC)

The earlier partial handoff above remains historical. Product/fixture delivery is
now complete; only strict package acceptance is pending. The final functional
command was `rtk proxy .venv/bin/python scripts/check-web-database-fixture.py
--workspace /home/tyler/Projects/hfcache/.scratch/dbj-008-functional/.scratch/database-ui-attempt-20
--caddy /home/tyler/Projects/hfcache/.scratch/web-005-offline-inputs-6q_nipjw/caddy
--certutil /home/tyler/Projects/hfcache/.scratch/dbr-008/functional-nss-tools-1/usr/bin/certutil
--browser-cache /home/tyler/Projects/hfcache/web/.cache/ms-playwright
--runtime-parent /home/tyler/Projects/hfcache/.scratch` in the private functional
checkout. All six root/prefix profiles pass: normal production UI; separate API
process reopen; real paused root/service/root backup and held restore. All API,
SQL, control, Caddy and browser completion proofs are valid; twelve typed worker
processes joined normally. No TLS bypass or browser sandbox weakening occurred.
Result SHA `7985e862580836052725bc1fdc98d70bb3735fc48a94616ffa5cafbe6cc8e816`;
small summary `.scratch/dbj-008/functional-attempt-20-summary.json`.
Final seven-file delivery5 import verifies every before/after hash; its two-file
delta tar SHA is `9891b2c610667fcd56fe1e3a06204f53771647e95293d40f41f806685f74b734`.
Root rechecked the exact final fixture:26passed8.79s, full Python/types/web
types/lint pass. Selected legacy history has an additional real-controller
storage-null component case (1passed5.25s).

Attempts1–19 are retained in the functional owner's validation ledger, SHA
`7c1904a77a9c2a13728f05b9c2494c53ebc4124f6bbf2f26451cf64132be5227`.
Attempt4's old wrapper incorrectly removed its runtime while its API lived;
that exact owned process required forced termination and its original runtime
evidence was lost. Remaining logs/build/cleanup evidence are retained, with no
acceptance claim. Atomic readiness and unconditional bounded join/retention
were repaired and tested before the successful run. Other failed functional,
static, fixture, import and compatibility attempts remain in the external
implementation record. Jobs' initial dependency symlink was replaced by an
independent frozen install and nineteen tests/types/lint/format requalified;
correction proof SHA `5774d21ea66de8d6ba8a22b562d12849a870d11b4acadf57fd1658989ea283a9`.

The actual accepted schema12 predecessor wheel process drill passes: unchanged
schema1 request/frozen intent, all twelve migration checksums, explicit refusal
of guarded request2/bootstrap2 by the old reader and old bootstrap1 by the new
reader, and coalesced one-job/two-binding/one-event counts unchanged by old reads.
Drill result SHA `965a24ef3da46f06b3c637bc7336142cd5fb4e1011f09d782a48d11c623d61e2`.
The strict source/wire digest is
`c4259fca00baa56a84bdfcf5e9624d9660f217e1f4c29a26bb3e745dd6b4a135`.
No runtime dependency or native migration changed. INV023's original-key recovery
constraints remain applicable to advanced legacy history; INV019/021/025 and
ADR147/168 changes document explicit selected authority and guarded Sync.

All22 affected human pages have independently checked dispositions in
`.scratch/dbj-008/human-doc-independent-review-v3.json`, SHA
`e927273c3e281cc925d4b2396ca768dea507047e3ef76660df191048fdb1b469`.
Normal guides now lead with saved Library/Settings/Jobs tasks, retaining every
historical anchor, legacy uncertainty requirement, licensing and provenance.

Strict attempt1 uses the existing owned Caddy/certutil paths above and
`PLAYWRIGHT_BROWSERS_PATH=/home/tyler/Projects/hfcache/web/.cache/ms-playwright`
with `rtk proxy env ... scripts/check.sh --require-web --with-build`.
Log: `.scratch/dbj-008/package-gate-attempt-1.log`; running session63382.
Frozen input manifest SHA
`9d97c071fec15179593c5ad2830ae69bb6a9bb4c0f3b0e40b77348c4355de67b`,
source-set SHA `834e8cfbece5f04e0111000750b3eb1a91452471628a5a2077bcf2b77a55acce`.
Independent verification confirms all1,223 inputs, exact modes/types and Git
inventory. Do not edit source/tests/human contracts until the gate ends; only
canonical agent evidence and ignored execution records may change. On success,
record the complete results and unchanged input proof, accept and commit this
package, then load DBJ009. On failure, preserve exact attempt evidence, fix the
specific cause, refreeze and rerun the required gate. DBJ009/010 remain unread.

Installed/production qualification, rollout, credentials/cohort/cgroup/UID/GID/
ACL/SELinux/NFS/root-service boundaries remain separately authorized operator
actions with DBJ007 prerequisites; source fixtures do not establish them.
No live schedule was enabled. Stage2 remains active; do not stop at task8.

### Gate1 interruption and corrective review (2026-11-12 19:34UTC)

Final independent Jobs review found that a lost Cancel POST acknowledgement left
the API client's key cache without its intended target. The subsequent well-formed
own-key GET could bind a different job before the store checked the pending intent;
it could also poison later correct recovery. Immediate POST acknowledgements were
already bound. Root intentionally stopped exact owned pytest PID2841743 using a
verified pidfd/SIGINT, allowed cleanup to finish, and observed gate exit2. Actual
partial result is3,550passed/52deselected579.06s, no test failure and no full-gate
claim. Log SHA `1925f1cd4267ad201dc03c182bff5a4ad833df4ea199fcde2ff5cbf9924d57c0`.
All1,223 source inputs are unchanged at exit, independently confirmed; stopped
manifest SHA `132e4a734863240936a61495a24a3fcbba3e84204e2f816bc771d6cd640e27f9`.

The narrowly scoped correction retains validated Cancel intent before POST dispatch
and binds key GET results before caching, plus an independent pending-target store
check for reconnect/cache loss. Two actual-client negative regressions first fail
as expected (2failed/12passed898ms), then20client/bounded-write cases pass804ms.
One lint attempt rejected a void shorthand; braces correction passes lint/format.
The independent store patch and full requalification remain pending. No source was
edited during gate1. Attempt20 functional evidence remains valid for its recorded
candidate; the forthcoming frozen strict gate must prove this corrected candidate.

### Active gate2 handoff (2026-11-12 19:38UTC)

Both layers are now integrated. The independent store two-file delta tar SHA is
`2a985d56a7899c3402ad91083d8da512e683bcd67f0b8ee4bbf5dbec8f5069e4`;
all before/after hashes verified before import. Root actual-client/store/component
command `rtk proxy pnpm --dir web exec vitest run test/job-actions.unit.test.ts
test/job-mutation-budget.unit.test.ts test/durable-jobs-state.unit.test.ts
test/DurableJobsWorkspace.component.test.tsx` passes43cases4.20s. Both types
configs and exact four-file lint/format pass; private store qualification passes17
cases3.46s. New negative cases cover wrong-target lookup before/after reconnect,
unpoisoned later correct lookup and refusal to retarget the original Cancel key
before sending another POST. No transport/native/schema change is needed: these
enforce the existing immutable-target and GET-only reconciliation contracts.

The independent functional audit binds all201Python product files,175 actual
imports,12 retained source proofs,7 owned fixtures and114 built web inputs to old
freeze1/attempt20; all six closure/restore proofs agree. Audit SHA
`56b852da1281001578ad8a8e01b1df6afb6de47d25197a24e6edb89c30c19011`.
It explicitly cannot qualify the four-file correction or the mismatch regression.

Strict attempt2 uses the same exact command/toolchain as attempt1 and is running
session78420, log `.scratch/dbj-008/package-gate-attempt-2.log`. Frozen manifest
`.scratch/dbj-008/gate-inputs-attempt-2.json` SHA
`37ab74ac3d1dad39e206cb1c2a7b6b72b911ba792fd37297a0649f2dd989eb3f`,
source-set SHA `6a9607a6f8e71ce485e026adf72b160063ea5281fef2847e20b1c9ded002eaa8`.
Exactly the two client/store source files and their two unit files differ from
freeze1; the other1,219 inputs agree. Source/tests/human documents are frozen
again until gate2 exits. No acceptance yet; continue through every web/browser,
actual six-phase database workflow, installation and wheel smoke phase. Preserve
any failure and verify all1,223 inputs at exit before accepting this package.

### Retained check attempts before final acceptance

Gate2 reported one known failure at58%: the unchanged JSON encoder corpus test
still required278 definitions although the reviewed export now has282. Independent
read-only narrow reproduction yields1failed/46passed6.71s, log
`.scratch/dbj-008/json-encoding-repro-gate2.log`. Root missed that separate exact
coverage count in the earlier corpus updates. Keep gate2 running to expose other
backend failures; do not edit its frozen inputs. After exit, retain its exact log,
counts and input proof, update only this oracle to282 while retaining every exact
byte/boundary check, recheck the whole module and run a new full strict gate.
Gate2 cannot be accepted as green; no new product defect is inferred from this
count mismatch. API/MCP/worker/recovery tests continue, with no other observed
failure at this handoff.

Exact commands/logs and ownership manifests are retained under `.scratch/dbj-008/`
and the three private owner lanes; these results are not substitutes for gate2.
The following records qualify earlier partial handoffs rather than erase them.

| Attempt/log | Observed result | Correction and actual recheck |
| --- | --- | --- |
| `backend-owned-attempt-1.log` |2failed/117passed4.22s; nonexistent test helper method | Correct `get` helper;119passed9.55s, then140passed26.48s with TCP/guarded admission. |
| `backend-wire-attempt-1.log` |3failed/212passed69.05s; missing independent nested-entry corpus and stale counts | Complete source corpus/counts;215passed42.62s. |
| `web-unit-attempt-1.log` |2failed/4594passed28.34s; same coverage/count mismatch |4602passed62.86s after correction; later additional cases included in final gate. |
| `web-component-attempt-1.log` |exit143 at unchanged120s watchdog while other heavy checks overlapped | Sequential run retained the original budget. |
| `web-component-attempt-2.log` |1failed/5003passed108.84s; malformed-bootstrap case used newly valid schema2 | Test explicitly refuses old1/future3;5005passed90.44s, no skips, unchanged budget. |
| `ui-surface-backend-attempt-1.log` |1failed/432passed42s; generic schema1 expectation included new bootstrap2 | Golden/model290passed2.41s; no durable archive schema change. |
| `fixed-navigation-attempt-1.log` |2failed/35deselected4.83s; encoded-slash Cached content alias incorrectly served HTML | Exact raw-URI route guard;2passed/35deselected9.04s and431surface cases34.01s. |
| `client-final-audit-attempt-1.log` |1failed/21passed1.52s; fixture grace24 violated existing seven-day floor | Correct fixture to336;22passed950ms; floor unchanged. |
| Python/web type checks | First Python check20errors; first web check contextual/optional/fixture errors; later web check4 exposed auto-removed defaults | Named strict export root model, typed fixture signatures and explicit optional read normalization; final Python0errors/30existing suppressions/77warnings and both web configs0. |
| Static formatting/lint | Ruff import/style/constants and new helper catalog classification refused; client audit unsafe string conversion; final Cancel fix void shorthand | Narrow repairs; full Ruff/format, web lint/types and223human/35helper alignment pass before freeze2. |
| `predecessor/format-drill-attempt-{1,2}.log` | Missing owned script import path, then missing fresh SQL parent | New owned parent/runpy context; actual predecessor-process attempt3 passes with unchanged migration/request identity. Partial prior state retained. |
| Final functional5 import preflight | Tar contained two changed files while manifest described all seven verified files; first import refused before writing | Verify all seven before/after hashes and only two changed archive entries, then import; final fixture26passed8.79s, Python/web types/lint0. Prior cell's checks applied to delivery4 and are not final5 proof. |
| Functional attempts1–19 | No complete source acceptance; path/readiness/driver/native-state/zoom/CLI/restore-control failures preserved in the exact owner ledger | Attempt20 passes all six phases, with the explicit attempt4 lost-runtime limitation above; new corrected source must still pass gate2. |
| `cancel-target-client-red-attempt-1.log` |2failed/12passed898ms; deliberately reproduces wrong-target acceptance and same-key retarget dispatch | Four-file client/store correction;43integrated cases4.20s; types/lint/format0. |
| `package-gate-attempt-1.log` |Intentional interruption, exit2;3550passed/52deselected579.06s; unchanged frozen inputs | No gate1 acceptance; reviewed immutable Cancel target correction follows. |
| `package-gate-attempt-2.log` |exit1;2failed/13284passed/52deselected2516.37s | Stale JSON corpus count278vs282 and Sync request single-ref inventory; no build/web/wheel phase reached. Exact two-test correction passes96cases22.67s; strict attempt3 required. |

Gate2 ended2026-11-12 20:20UTC, log SHA
`6def01787ef0b68a322df30941df5c65fdfc6ddd179f59fdbe000527b4ef37f3`.
Root end manifest SHA
`6c25632a10c3f2ac1aae8f9b07e608c1ab9a06af02a2216323ddc6028c7a19d3`
and independent end-proof SHA
`3f017f4fa00dd959908434536fcf460efec9f755497bcdc74fa68fa59d5889be`
confirm all1,223 frozen inputs unchanged, with no inventory/mode/type drift.
Only after exit and both checks did Root update `test_json_encoding.py` to282
and `test_rest_security_gate.py` to require the exact two Sync model references,
closed guarded/nested-entry field sets, required fields, schema2 and jobs-v1.
All existing exact-byte/boundary, original schema1 and no-host-authority checks
remain. Full affected modules command `rtk proxy .venv/bin/python -m pytest -q
tests/unit/test_json_encoding.py tests/unit/test_rest_security_gate.py` passes
96cases22.67s, Ruff lint/format pass. No product/wire/native/dependency or human
contract changes result; this repairs the test inventory for the already reviewed
contract. The test-only delta still needs the complete strict gate.

### Active gate3 handoff (2026-11-12 20:24UTC)

Independent review of both exact test hashes finds no weakening or product
change, report SHA
`abf71a707f194d6d191f04049a86850d83ff69cfd81201539abd4a13272c1775`.
Strict attempt3 runs the same complete owned-toolchain command, session52184,
log `.scratch/dbj-008/package-gate-attempt-3.log`. Manifest
`.scratch/dbj-008/gate-inputs-attempt-3.json` SHA
`f06759bf86ade00ceb182b9e0581540c78763dadbbd7bf72c029ed6f7182f238`,
source-set SHA `e9b2ddfa2765c7f4530e121d3d7801d2766aba97f5824bdf177d888704ada0ac`.
Exactly those two tests differ from freeze2; the other1,221 inputs agree.
All1,223 source/test/contract/human inputs are frozen again. Only agent evidence
and ignored execution notes may change until exit. Await every backend, web,
browser, actual database-workflow, installation and wheel-smoke phase and final
unchanged-input proof. No acceptance yet. DBJ009/010 remain unread; continue to
them only after this package is accepted and locally committed.

### Gate3 result and current interruption handoff (2026-11-12 21:12UTC)

Strict attempt3 exits2. Actual backend result:13,286passed/52deselected2524.22s.
Source build, all three locked base/server/server-plus-MCP wheel installation
profiles, web frozen install,282-definition wire check and full web lint/format
pass. Full web typecheck then finds TS2345 in the new negative Cancel fixture at
`web/test/durable-jobs-state.unit.test.ts(370,13)`: generic `success` inferred
`schema_version:number` instead of literal1. Web unit/component/browser/actual
API fixtures and wheel smoke phases were not reached; no whole-gate acceptance.
Log SHA `e8999de049afb08251951bd8db035b859cd345a37e7c3c61f5a120d329b2dbac`.

Root end-manifest SHA
`1ef30095522ed22c9bc03996f65aa5e3628063710d15acc35f1e7ee4230b7a57`
and independent end-proof SHA
`751b1f50640afa0a5bf2ce0a570720fa30b482b4069bb5195b8d0df402495de4`
confirm all1,223 frozen inputs unchanged, with no mode/type/inventory drift.
An additive correction SHA
`4741d412d174feaa7fbe1379be2b2aea873cfc74a318a121fbbda69b59a21023`
corrects only the independent report's manually summarized diagnostic column;
its captured log line is exact. Prior evidence is immutable.

The private Jobs typecheck actually covered only `tsconfig.json` and missed the
`tsconfig.node.json` program containing unit tests. That stated command passed,
but did not qualify the unit test's compiler types. Root also failed to run both
configs after importing that patch. Scope addendum SHA
`1b8351310206a947be7ddec7f36f550f25e0f82f67f3bcb413d59e776db66368`
records the limitation without rewriting earlier reports. After gate exit and
both end proofs, Root changed only the fixture to `schema_version:1 as const`.
Product/wire/native/contracts/dependencies remain identical to freeze3.

Before the next strict run, sequential owned qualification now runs every web
phase: wire/lint/both type programs, strict/auth/metadata checks, unit/component,
production build/browser/zoom, real API React reads and all indexed/observation/
recovery/database Caddy/SQLite workflows. This avoids treating the previously
unperformed phases as passed. Runner session68580, log
`.scratch/dbj-008/web-preflight4-runner-attempt-1.log`; each exact command, phase
exit and duration is retained in `.scratch/dbj-008/web-preflight4-results.json`.
Input manifest `.scratch/dbj-008/gate-inputs-preflight-4.json` SHA
`c98c747bae64ba08f7d6440c49744424fea0bc04af358f83ae279d78067a8775`,
source-set SHA `6bfe97459bf305ea5209993931a93ccc020289109bdc733ce020608d426fdd41`.
Only the one fixture annotation differs from freeze3; all1,222 other inputs
agree. No source edits while qualification runs. After all web phases actually
pass, refreeze identical inputs and run the full strict repository gate4; partial
backend success or this web qualification alone cannot accept the package.
DBJ009/010 remain unread. Stage2 remains active, stages3–5 draft, local delivery
only and all previously stated operator/production/publication limits remain.

### Current web qualification handoff (2026-11-12 21:20UTC)

Sequential preflight1 passes both TS programs32.164s, full lint66.034s, strict/
auth/metadata checks,4624unit/no skips21.802s,5010combined/no skips93.285s,
and production build3.596s. Component coverage:90.8% statements,86.58% branches,
92.35% functions,92.4% lines. Built browser then fails14cases/2passes122.059s:
the shared synthetic fixture still emits unsupported JSON bootstrap1. Screenshots
show the correctly refused startup shell, not legacy forms or Library. Actual
Chromium and HTTP listener both close normally; artifacts remain in
`web/.artifacts/browser-79Xss2`. Log SHA
`76f7da24ffab35ab13069138c04108f9cc2ef2a9787b0dad47378a1ee934b455`.
All1,223 preflight inputs remain unchanged at exit, end-manifest SHA
`afe7d33adb3c7d51e6a75c553c27bff76f56ade9be5f94aca60c8158fb350140`.

Parallel read-only inventory also identifies the older installed functional
driver's bootstrap1 expectation. Root corrects only
`web/test/browser/source-fixture.ts` and `web/test/functional-api/driver.mjs`:
schema2 plus explicit complete legacy authority. Synthetic `read_profile:null`
and HTML/build/UI contract1 remain unchanged; the actual legacy driver does not
gain selected-database or host authority. Original legacy recovery, unknown
outcomes, viewport and destructive assertions remain. Syntax/Prettier pass.
No product or human contract changes are needed: the fixtures now follow the
already reviewed bootstrap2 contract. The independent one-line literal review
is SHA `d760b84bf3d93203a06ed9cd437dbaa7c20ab57435dceb94040d8dff7a1443a0`.

New runner2 preserves every prior log/result and reruns full lint/both types/
strict/auth/metadata/browser/zoom, then all five actual API/indexed/observation/
recovery/database fixtures. Session4286, log
`.scratch/dbj-008/web-preflight4-runner-attempt-2.log`, per-phase exact commands
and exits in `.scratch/dbj-008/web-preflight4-results-2.json`. Frozen input
manifest `.scratch/dbj-008/gate-inputs-preflight-4b.json` SHA
`9c56ddc5d3c7133a428dd5417fbcf5095f73c1dfbe30c83003152cbd7dc8a84a`,
source-set SHA `2da56e58e9fc2fd16480b63a584883eb78b6f360537a1d84d0b32a5da7406f0c`.
Exactly the two owned fixtures differ from preflight1; all1,221 other inputs
agree. No edits while it runs. Strict gate4 has not started and remains required
after all current-candidate web qualification passes. No package/stage acceptance.

### Current remaining-fixture handoff (2026-11-12 21:25UTC)

Preflight2 passes lint65.621s, both TS programs32.109s, strict/auth/metadata,
all16 built-browser cases48.893s and actual zoom5.706s. Independent47-file
bootstrap inventory/review finds no remaining stale bootstrap construction or
assertion, SHA
`881dd26446f4fadde6e19388a899c1f9740f777656f46ef5e850e941ebd70f97`.
Legacy indexed read profiles remain permitted by the older driver; only its
explicit authority profile and JSON version changed.

Real API/React then fails one display-count assertion (root1failed/7passed17.7s):
all942 native originals validate and all four incorrect wires are refused, but
the test text still expects937. Owned Chromium closes; complete evidence remains
in `.scratch/web-read-fixture-8023r6e1`. Browser log SHA
`95126095f19c8e817b742da1ecb75af6a8ca9ba631ae7902b06d97dbdbc19cc9`.
All1,223 inputs are unchanged at exit, end-manifest SHA
`711fa6c5b9ce4a09b8fb241e1165f2e04b5372a49e0598f7a703a2416d7151f4`.
Root independently verifies936 original native corpus cases plus six independent
goldens equals942, then changes only that existing exact text expectation in
`web/test/read-api/read-api.spec.ts`. The validation/rejection logic stays intact;
lint/Prettier pass. Search finds no other obsolete937/931/278 count in source
tests/scripts. No product/wire/contract change.

Remaining five real API fixtures run sequentially in new runner3/session56627,
log `.scratch/dbj-008/web-preflight4-runner-attempt-3.log`, per-phase commands and
exits `.scratch/dbj-008/web-preflight4-results-3.json`. Real API/React passes
32.242s and indexed Caddy/Basic/SQLite passes60.931s; durable observation is
currently running, followed by recovery and the six-phase database UI fixture.
Input manifest `.scratch/dbj-008/gate-inputs-preflight-4c.json` SHA
`b6f2d5802a75adac1b1a9460990d89efdb50a02ac1fb6238e6e6a2260e180801`,
source-set SHA `c4835ccbf8ca2357f803474ee829e10b7852bbfefcc3850aec694d0e76a220b3`.
Only the one count assertion differs from preflight2. No edits while this runs.
The whole strict gate4 remains required after current-candidate qualification;
DBJ008/stage2 are not accepted and DBJ009/010 remain unread.

### Active strict gate4 handoff (2026-11-12 21:33UTC)

All five remaining API fixtures pass for the current source: real API/React
32.242s, indexed Caddy/Basic/SQLite60.931s, durable observation39.627s,
retry/cancellation/recovery74.871s, normal database UI271.108s. The last proves
all six root/prefix full/reopen/fenced-restore phases with source acceptance true,
normal production build true, all closure proofs valid and short runtime removed
only after success. Installed/production acceptance remain false. Actual result
`.scratch/web-read-fixture-4lw_789d/result.json` SHA
`8286c031d5ac4b7c8ea23b416fd6a605f62c6227c732a63c5a73952f815ba10e`;
small summary `.scratch/dbj-008/current-functional-preflight-summary.json`.
Independent count-review SHA
`62b52251b96170e0a2bdacd8ceec1cc78084487faeee71bfd0aa5d8dc54a198f`
confirms only937→942 changed and all four incorrect-wire checks remain.
All1,223 qualification inputs verify unchanged at exit, end-manifest SHA
`24993ea1206b25cd44d10b00e149b1fd04c3d9545f979934cb71209c34abbc58`.

Strict attempt4 is now running session30348, log
`.scratch/dbj-008/package-gate-attempt-4.log`, using the same exact full command
and owned Caddy/certutil/browser paths retained above. Frozen manifest
`.scratch/dbj-008/gate-inputs-attempt-4.json` SHA
`34452d98a6ec9479514f3d13fbcbe8f09a78c3cfd320c0bd5df6c462384c5c2b`,
source-set SHA `c4835ccbf8ca2357f803474ee829e10b7852bbfefcc3850aec694d0e76a220b3`.
These are identical to the fully qualified candidate. Only four test files differ
from gate3: literal annotation, synthetic bootstrap, older driver bootstrap and
native roundtrip count. All product/Python/native/wire/contracts/human docs are
identical to gate3, whose13,286 backend cases passed. This does not waive the
new whole gate; wait for every phase and final source-input proof. No source,
test, contract or human-document edits while it runs. Only agent evidence and
ignored execution records may change. Preserve every prior failed attempt.

On complete success: retain exact final log/hash/counts and built artifacts,
verify unchanged1,223 inputs and human-review scope, accept/local-commit DBJ008
under existing policy, update progress/selector, then load DBJ009 only. Complete
DBJ009 and DBJ010 before accepting stage2/clearing selection/stopping. Stages3–5
remain draft; installed rollout and every earlier production/publication/live
schedule/NAS/mount/security/archive-initialization limit remain unchanged.

Independent current six-profile audit passes with no gap, proof SHA
`d4d11ad7386525659801e3c69e6e4d9884ac4c8ebb9f49de77c4f0fded87e352`.
It binds all1,223 preflight start/end/strict4 inputs,201Python modules,114actual
built web inputs,175actual imports,12retained source proofs and seven owned
fixture files. Read-only owned SQL checks independently verify frozen retry
parent/entries/policy/version/SHA1 despite changed headSHA2; unchanged original
failed data; exact stored CLI child outcome; same-ID progress/events; safe native
cancellation versus protected Needs attention; original current reference and
three publication-file hashes; twelve clean worker birth/FD/finish/join0 proofs;
ten normal API lifecycles; both fenced backup/restore lineages and missing-graph
503; six absent finished browsers; all fourteen MCP tools, eight Axe route checks
and disabled schedules. It grants source qualification only. Independent strict4
initial freeze proof SHA
`b51db06715b24b1c257327a1b01017855e9833d69c20264449c0c12fdf8dbb97`
confirms all1,223 bytes/modes/types/inventory and four test-only deltas from3;
all previous reports remain immutable. Whole-gate4 acceptance still pending.

## Completion evidence

Accepted2026-11-12 for this coherent local commit, based on actual source and owned
fixtures. Base `d4ee5afcb5c3854cbbb5c749b33b571543280aec`; final non-agent input
source-set SHA `c4835ccbf8ca2357f803474ee829e10b7852bbfefcc3850aec694d0e76a220b3`.
Normal selected-database Library/Settings Save and version-guarded Save-and-sync,
server-owned Jobs history/detail/progress/Retry/Cancel and fresh-session recovery
work without browser-storage prerequisites. Explicit bootstrap2 identifies the
selected authority; guarded Sync2 binds caller preconditions while preserving
stored frozen execution1, original schema1 key hashes and all twelve native
migrations. Principal/session fences and bounded GET-only lost-ack recovery bind
Cancel targets before caching and independently after reconnect. Legacy unknown
jobs/protected effects remain advanced immutable history with no replay authority.
Stage1 reads, archive mutation exclusion, consumer publication guarantees and the
fourteen read-only MCP tools remain intact; no runtime dependency was added.

Final exact command:

```bash
rtk proxy env \
  HFCACHE_WEB_INDEXED_CADDY=/home/tyler/Projects/hfcache/.scratch/web-005-offline-inputs-6q_nipjw/caddy \
  HFCACHE_WEB_INDEXED_CERTUTIL=/home/tyler/Projects/hfcache/.scratch/dbr-008/functional-nss-tools-1/usr/bin/certutil \
  PLAYWRIGHT_BROWSERS_PATH=/home/tyler/Projects/hfcache/web/.cache/ms-playwright \
  scripts/check.sh --require-web --with-build
```

Gate4 exits0 with `all checks passed`; log
`.scratch/dbj-008/package-gate-attempt-4.log` SHA
`9f1cc45cd7d5fe88c03dd2090d702961b54d159fd8aceee6ffc4c3d064a09a4f`.
Results:13,286backend/52opt-in deselected2571.14s; full Python format/lint/types
(0errors,30existing suppressions/77warnings);223human/35helper alignment; build
and all three locked installation/import/help/version profiles;282wire definitions;
full web lint/format/both type programs/strict/auth/metadata;4624unit20.57s and
5010combined93.36s with no skips;90.8% statement/86.58% branch/92.35% function/
92.4% line coverage;16sandboxed built Chromium cases47.4s; actual200% zoom/320CSS
keyboard/scroll/pagination; all five root/prefix API/indexed/observation/recovery/
normal-database fixtures;16wheel/installed CLI/catalog smoke cases52.16s.

Final normal-production database result
`.scratch/web-read-fixture-vy6l9hdj/result.json` SHA
`dff6137d285bd5122d14a02a287b3fc0585345808e15372309ad38cffb001fe3`
proves six full/reopen/held-restore profiles, source acceptance true and installed/
production acceptance false. The independently audited immediately preceding run
uses identical source inputs and proves exact native SQL, worker/process/publication,
CLI/MCP and restore facts as recorded above. All1,223 inputs verify unchanged at
exit, including kinds/modes/inventory: root end-manifest SHA
`a58e85e52b7291690f955b708a961ab5067239f5374ecb1ab87b7116168e9485`,
independent end-proof SHA
`a29b4888e60947446205fb943c2eb2c717cd124f036bd96918ee31175d14cddf`.
Earlier gates, component watchdog/count failures, fixture/type/driver/corpus errors,
preflight refusals and the explicitly lost attempt4 runtime remain preserved above;
none is relabeled as acceptance.

The actually tested schema12 wheel is retained at
`.scratch/dbj-008/schema12-wheel-from-gate4/hfcache-0.3.4-py3-none-any.whl`, SHA
`4e4990bad73159c24dea264c59fbf21e184e84eb5450ca58a871e8163fd71a91`;
all201Python modules exactly match frozen source. Source artifact SHA
`631584336b018802e9dd5c4a43f479abbd6db79cadbb5cf2a62736de7319fc37`;
artifact/module proof SHA
`6a443295216a4ce2bc571227a67550252736e23628fab85e1d42acd8212386a9`.
The actual accepted predecessor-process format drill remains passed, preserving
all native checksums, frozen intent and old key hashes with explicit protocol
version refusals. Accepted local commit identity will be bound to these artifacts
in the ignored execution record after commit; publication is not authorized.

All22 affected human-page dispositions,336historical anchors,1024local targets and
18JSON/22shell examples are independently reviewed with zero findings, proof SHA
`e927273c3e281cc925d4b2396ca768dea507047e3ef76660df191048fdb1b469`.
INV019/021/025 and ADR147/168 changes are current; INV023's valid original-key
recovery requirements/history, attribution and provenance remain. No operational
example was executed against a deployed host.

Installed qualification/rollout is separately authorized and remains blocked/
unperformed with DBJ007's concrete credentials/principal/cohort/cgroup/UID/GID/
ACL/worker-filesystem/SELinux/NFS and root-service barrier/drain prerequisites.
Qualify a matching server/frontend pair and protected host authority before any
installed drain/import/backup/verify/cutover, fenced restore or controlled downgrade.
Imported schedules remain disabled pending a separately authorized operator
transition proving no duplicate host/application writers. No push, publication,
deployment, production-data access, NAS/mount/security change or initialization of
an existing archive occurred. DBJ008 source acceptance does not accept stage2:
DBJ009 and DBJ010 remain required, next eligible task DBJ009; stages3–5 stay draft.
