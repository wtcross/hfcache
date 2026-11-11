# DBJ-002: Implement database-owned library configuration

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-001](dbj-001-authority-contracts.md) |
| Owner | Codex, authorized stage-2 execution |

## Outcome

Allow ordinary library changes through transactional resources while retaining privileged deployment boundaries.

## Required context

DBJ-001; stage-1 schema/policy services; `api/configuration.py`, `config.py`, `server_config.py`; existing editable/protected field definitions and tag normalizer.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Promote library intent/tags and supported product settings to authoritative tables with optimistic resource versions, canonical validation and audit entries in the same transaction.
2. Add typed save/update/remove/disable operations; stale versions return a conflict preserving intended edits. No global whole-file byte hash is required for unrelated tag edits.
3. Keep deployment authority/credential paths/endpoint trust protected and out of editable product DTOs. Persist secret references only from approved bootstrap/provider sources.
4. Preserve historical and unmanaged placements and publication evidence when intent is removed or disabled. Save without Hub/NFS contact; Save and sync uses an explicit separately described job admission.
5. Implement import/export as explicit administrative interchange, not a continuously synchronized second TOML owner. Keep compatibility routes bound to the selected authority mode.

## Acceptance criteria

- Tags, enabled state and revision intent save atomically with version/audit records.
- Concurrent edits to independent resources do not unnecessarily conflict; stale edits cannot silently overwrite.
- Saving while Hub/NFS are down succeeds for valid intent and does not imply sync readiness.
- Removing configuration never prunes artifacts or silently alters an accepted job.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update the configuration/API references and web editing task guide with Save versus Sync and conflict recovery. Retire whole-TOML ceremony only for resources actually replaced.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

The procedures below are required acceptance layers. Current observed results
and exact commands are recorded here and in the chronological evidence below.
Use real SQLite/process/storage boundaries where the procedure requires them; mocks
do not prove those properties. Full details are in the
[testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Required procedure | Result | Evidence |
| --- | --- | --- | --- |
| Unit | Test validators, version checks, protected fields, tag semantics and intent/publication separation. | passed focused | Main104-case resource/privacy/cursor cohort31.69s; strict full gate pending. Exact command and log below. |
| Integration | Test concurrent real DB edits, transaction rollback and authority-mode routing with legacy import/export fixtures. | passed focused | test_library_state.py real SQLite CAS, rollback, immutability, migration,10k boundaries; native COMMIT/registration and all8response handoffs in test_library_privacy.py. Trusted resource attachment is tested; deployment selection remains later scope. |
| Functional | Use the actual API to add/edit/disable/reconfigure entries while storage/network are unavailable; verify outcomes and preserved publications. | passed focused | test_library_api.py actual TCP root/prefix and fresh clients, denied artifact/Hub/helper access, protected grants, conflicts and shared owner. Browser replacement and production selection are not claimed. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed focused | 12updated human pages;221human/32helper alignment,824local targets,23new link/heading checks and exercised TCP/golden/wire examples. Current page hashes recorded below; no retirements. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | Strict attempt5 exit0:11392default tests, full web/build/install profiles and16wheel smoke tests. All1005frozen inputs unchanged. Exact command/results/hashes below; failures retained. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Authorized execution completed after DBJ-001. The chronological
checkpoints below retain implementation choices, failed attempts and the next
action. The status table above is canonical; checkpoints describe their actual
point in execution, not a second current-status tracker.

## Completion evidence

Accepted 2026-11-11 against strict gate5, exit0, and its unchanged1005-input
source cohort. Final evidence and limitations are recorded below. This local
commit delivers SQL resources and their owned validation. Runtime selection,
migration/source-byte provenance, scheduling, durable jobs and integrated editing
UI remain later packages; this trusted injection seam is not deployment cutover.

### Activation and implementation ownership

Activated after DBJ-001 local commit08ae50b and its passing backend gate. Working
tree clean. Root owns appended schema migration, library models/service, REST
resource adapter/lifespan integration and human contracts. Independent tests own
only tests/unit/test_library_state.py in isolated .scratch/dbj-002-tests worktree;
no concurrent writers share this checkout. Read-only API-boundary review supplied
exact POST/admin preparse and lifespan seams.

Design: preserve all four accepted migration checksums; append normalized product
intent/tags/dependencies, immutable version/audit records and frozen policy versions.
Borrow the existing ReadIndex write owner. SQL CAS guards every conditional mutation
and audit in one short transaction; no Hub/NFS/helper calls inside Save or SQL.
Tombstones retain versions to prevent remove/recreate ABA. Independent resources
never share a whole-file hash. Import/export is explicit bounded administrative
interchange, not a continuously synchronized TOML writer. Runtime deployment mode
and actual migration selection remain DBJ-007; owned API fixtures can inject the
controller service without granting public/bootstrap selection early. Refuse legacy
configuration installation whenever the SQL owner is attached. Static POST actions
use Boundary.command_routes/admin CONFIG_WRITE before body reception; reads require
CONFIG_READ, preserving Basic/bearer capability separation. No host authority edit.

Next implement pure DTOs, migration and service, then actual REST owned outage/
conflict/import fixtures. Review ADR168/INV025 and INV024 stage1 preservation;
update configuration/API/schemas/server and web editing guidance with exact current
availability. Keep whole-TOML helper procedures while their legacy profile is supported.

### Implementation checkpoint and attempts

New library_models/schema/state modules and api/library.py are implemented in the
primary checkout. Fifth checksummed migration appends current heads, immutable
versions/tags/dependencies, policy history and conditional audit guards. Save CAS
and audit/version/head/children commit in one ReadIndex.submit transaction; a stale
request inserts no audit/version. initialize is explicit initial-only bounded
interchange; it does not select deployment authority. Parent API optionally
borrows the exact controller service (no second owner/no borrowed close), preserves
archive root/UUID and refuses legacy config installers/read/managed preview with
SQL attached. Generic legacy new admissions refuse; original observations remain.

New static /api/v2/library routes use existing Basic config grants, authenticated
POST/body/CSRF bounds and read envelopes. Actual selectable bootstrap mode remains
DBJ-007. No new runtime dependencies/MCP tools or archive changes. Runtime injection
is an owned fixture seam, not production migration. Exact API/wire integration is
being validated before any completion claim.

Independent isolated library-state tests own only test_library_state.py, copied to
primary.46pass in2.21s, Ruff/targeted Pyrefly0errors. Test SHA256
39dd1e7e6dde0e43a5e2d7e64193e01ebf679e0b617e1ac2149edb38b4cd1fa3.
Source in .scratch/dbj-002-tests; logs .scratch/library-tests under that worktree.
Initial test attempt1:5failed/39passed from nonexistent error.code introspection,
repaired to problems[0].code; attempts2/3/4:44/45/46passes. Final log SHA256
5953b2415f06b56cf2bd254b2f9fc8271e035f67b5afdfb73cec37c6c655a84d.

Primary schema regression attempt1:50passed in13.34s (projection schema + database
API). Combined primary library/projection/database/managed-config/command selection:
130passed in24.77s (.scratch/dbj-002/combined-attempt-1.log). Targeted types attempt1
0errors; API types attempt2 found unbound local OperationError and wrong identity
attribute names, fixed; whole-project attempt3 is0errors. Initial Ruff findings
were Pydantic-runtime imports, formatting, constant-only SQL construction false
positives and route-factory size; fixes/rationales are narrow, no checks weakened.

Actual TCP root/prefix tests added in test_library_api.py. API attempt1 had3setup
errors because strict ReadIndexConfig directory requires a string, not Path.
Attempt2:2failed/1passed because DTO validation is existing422, not400. Assertions
corrected, fixed-secret test fixtures hide ephemeral password representations.
Attempt3 adds explicit artifact open/stat/scandir denial and forbidden Hub/helper
construction during the real listener journey, plus deterministic interchange
golden fixture; currently running. All log files remain .scratch/dbj-002.

Wire implementation is isolated in .scratch/dbj-002-wire branch codex/dbj002-wire.
Its exact owned files include wire_registry/schema/audit, required TS semantic
ports/audit, generated contracts/generated.ts and focused tests. It must copy only
those reviewed files back; temporary root model/source copies are not delivery.
Read-only review expanded ownership for honest custom validator ports instead of
skipping hooks. Preliminary isolated Python38 and web27 focused tests pass; final
source pins and generation await root API freeze. Models/API currently frozen
except any real test failure correction. Root retains sole primary write ownership.

Next finish actual TCP/outage/admin/pagination coverage, integrate reviewed wire
patch, update exact human contracts/web editing/runbook guidance and inspect
service/schema invariants. Run all affected tests, links/examples and repository
gate; leave DBJ-002 in_progress until required observed acceptance passes. No
DBJ-003 or later task context has been loaded or activated.

### Final-review corrections before gate

Combined primary attempt3 passed368 in45.56s (library/state API/projection/database/
legacy managed config+commands/goldens/wire), with export IR matching audited
sources. API attempt3 + goldens passed195 in14.21s; actual TCP root/prefix journeys
mechanically deny archive open/stat/scandir, Hub construction and helper access.
Whole-project format/lint/types and docs221/32 passed before the final corrections.

Independent wire patch integrated from .scratch/dbj-002-wire/.wire-delivery.patch
SHA256c88638cf29c1610ba97ccd8a3f9239df7e94e5716188091b7174f44eea7eefd4;
initial10owned files only, no source fixture copies. Incremental patch
.wire-incremental.patch SHA256746a5265d6daedc34145882fc1d3a421e38bb11b1edca3d995779c63ac549aa5
adds explicit100-entry query/output caps; Python41/browser164/types0/export225 pass.
.wire-required-version.patch SHA2560830697b6517bce64f6ec572d8db19c95d3112177edd7b2d0779a59b014065ff
requires explicit strict schema1 for interchange (including missing/bool/float/
future negatives); Python41/browser165/types0/export225 pass. All patches are
applied. Root API Library renderer privacy change below needs one final source
pin update before export/gate. Original patch logs/hashes remain in that worktree.

Review added policy-head monotonicity and immutable import-time triggers. The
new policy regression test first passed bootstrap as principal by mistake:
combined attempt2 had1failed/84passed in26.68s. Corrected to ADMIN, no product
failure. Combined attempt4 passed243 in11.08s after explicit interchange schema1,
symmetric canonical8MiB import/export refusal and the policy trigger fix. Byte
bound and missing/schema-invalid version regressions are now added. DTOs use
existing version/tag/retention validators; no dynamic credential authority fields.

Documentation now distinguishes implemented SQL resource adapters from unavailable
durable job routes/deployment selection. Attached resource ownership blocks generic
legacy archive/job admissions and config installers but retains independently
authorized protected host schedule/observer effects and exact outcomes. Full host
scheduler drain/freeze belongs to cutover, not to this fixture injection seam.
No stale TOML installed-validation credential resolution occurs when SQL attached;
that path refuses409 while pure candidate syntax remains separate.

A final security audit found a real known-credential persistence flaw: a valid
registered synthetic tag-shaped credential could be saved and later rewritten by
response sanitization. Root adds a bounded folded secret scan across all persisted
SQL parameters, with registry registration fenced through the actual SQL commit.
ReadIndex accepts only trusted pure transaction guards, never worker callbacks or
external I/O; expected HfcacheError refusal rolls back without poisoning the owner.
Library response encoding also checks under a stable registry and refuses unsafe
current values rather than publishing a mutated resource DTO. Dedicated real SQL/
queue/registration-race/API regressions are being written in the isolated tests
worktree (only test_library_privacy.py owned there). Initial post-guard existing
library/API/database/pool selection passes158 in14.41s. Expanded privacy attempt2
and type attempt7 currently running. This finding blocks gate/start/completion
until its regressions pass. No stage-2 acceptance is claimed.

Remaining cutover handoff is explicit: stage1 reads/collector still use their
existing policy snapshot; saved SQL intent must overlay those seams before runtime
selection. Current initialize has actor/time/normalized imported values but not
original source-byte migration ledger provenance. Both that ledger and protected
scheduler transition remain required DBJ-007/008 work before stage acceptance.
The current profile remains unselectable, schedules are not activated, no live
stores or deployment authority were touched. Stages3–5 remain draft.

Strict gate attempt1 was deliberately interrupted (exit130 during early pytest)
for a final export-boundary correction: its separate identity/policy queries spent
two rows, preventing the documented10k export under the default10001-row budget;
with larger configured budgets, an above-cap library could instead hit an unhandled
DTO validation error. Combine policy/identity into one row, bound export to cap+1
and classify excess count as413. Legacy bootstrap import above the interchange
cap also gets a classified413 rather than raw model validation. Add actual10k
SQLite export/default-budget and above-cap tests before restarting the gate.
The interrupted log remains .scratch/dbj-002/package-gate-attempt-1.log; it is not
passing acceptance. No API/model source pin changes are needed for this service fix.

### Corrected final source cohort

Privacy test file integrated from .scratch/dbj-002-tests/tests/unit/test_library_privacy.py
SHA136b48d540831cb5ae217986c25818b936d92c37ec53e1405b17b72b987f6fef.
Independent final20pass in6.71s; native COMMIT proxy forwards the real SQLite
commit, proves registry registration remains blocked and independently reads
old/new committed state. Source/API exact/folded secret writes refuse422/HFAPI006
with unchanged versions/audits; late reads refuse503/HFAPI009. Child log final
SHA822b9b1db819e51c0cdad59f00e3b0e808f0e2447ed50c5f8b9e1c2c217a628b.
Child failed attempts retained:12failed/4passed old taxonomy expectations;
2failed/14passed omitted required schema;16passed then expanded20passed.

Wire privacy-source patch integrated (.wire-privacy.patch) SHA256
 e4299c90e11840e12d8cee5e96c7ccd8214260ef93ed75904ac7c34754a5d1d6.
Only wire_audit/contracts/generated identities changed, not semantics. Final
isolated wire41/browser165/types0/format/lint/export225 passed. Root export checks
agree. No private registry is ported to browser validation or exposed to clients.

Primary final focused attempt1 passed545 in36.84s; final API/privacy25passed
in16.54s. Privacy/database/logging/taxonomy attempt3 passed290 in16.04s. Expanded
actual resource API paging/query-negatives and shared indexed-owner lifespan
checks passed with60API/state tests in15.52s. Source count correction then passes
83resource/API/privacy cases in20.38s, including two actual10k configurations at
default/expanded read budgets, classified10001st-entry export refusal and atomic
oversized legacy-bootstrap refusal. This is correctness evidence, not a new read
latency benchmark. No test/result claims production NFS or installed security.

Taxonomy now follows existing classes/status/exit semantics: stale config versions
and legacy configuration route conflicts are RequestError007/409/exit10; missing
entry is007/404 rather than operation-history013; invalid private input is006/422;
hard interchange count/bytes are006/413; runtime privacy work capacity005/503;
unsafe stored values009/503; unsafe/uninitialized local SQL authority023/503.
CLI taxonomy text is amended for application authority and editable resource
versions without allocating/reusing a code. Guard refusals retain the SQL owner.

Whole-project pre-gate format1079 files, lint, types0errors/30existing suppressions/
75existing warnings, wire225 and document221/32 checks pass. Two new contextmanager
Iterator deprecation warnings were corrected to Generator (no suppression);
first edit missed its combined redaction import and type attempt10 caught that,
corrected in attempt11/12. A warning-diagnostic command first used invalid
--minimum-severity (exit2); corrected --min-severity warn showed the two new and
75existing warnings. API tuple query negatives fixed one HTTPX parameter inference
error from type attempt8. All diagnostic logs remain .scratch/dbj-002.

Strict gate attempt2 runs the exact owned DBR010 Caddy/NSS tools and existing
Chromium cache, with runtime parent .scratch/dbj-002. Caddy version2.11.7 and NSS
help execute; no system package, credential, policy or mount change. Command:

```bash
rtk proxy env HFCACHE_WEB_INDEXED_CADDY=/home/tyler/Projects/hfcache/.scratch/web-005-offline-inputs-6q_nipjw/caddy HFCACHE_WEB_INDEXED_CERTUTIL=/home/tyler/Projects/hfcache/.scratch/dbr-008/functional-nss-tools-1/usr/bin/certutil HFCACHE_WEB_INDEXED_RUNTIME_PARENT=/home/tyler/Projects/hfcache/.scratch/dbj-002 PLAYWRIGHT_BROWSERS_PATH=/home/tyler/Projects/hfcache/web/.cache/ms-playwright scripts/check.sh --require-web --with-build > .scratch/dbj-002/package-gate-attempt-2.log 2>&1
```

Session17667 owns the running gate.1004source inputs frozen at
.scratch/dbj-002/gate-inputs-attempt-2.json; source must rehash unchanged before
acceptance. Gate has passed lock/sync/export/format/lint/types/docs and is running
11300+offline tests, then build/wheels/web/browser/Caddy and wheel smoke. Required
result remains pending; do not accept or start DBJ-003 until it passes. Agent
record changes are excluded from this frozen source cohort. Current selector
continues DBJ-002; no other plan was activated. No runtime deployment selection,
production data, push/publication, schedule activation or later-stage work.

### Strict gate attempt2 and repaired acceptance inventory

Attempt2 exits1:13failed/11353passed/52opt-in deselected/3errors in1410.07s.
Original full log retained .scratch/dbj-002/package-gate-attempt-2.log. No build,
web or wheel-smoke acceptance is claimed from that failed run. Failures split:

- Shared original wire corpus lacked SaveLibraryEntry (then other new request/
  resource factories), causing the serialization/body/visibility/sanitization/
  redaction/corpus integration failures and three fixture errors. Repaired with
  hand-authored Python-original samples, all225definitions/86route modes,601
  originals and2000negative cases; exact model/route-set assertions remain.
- Independent REST security inventory omitted the eight new methods. Extend its
  explicit independent URL lists, bad-bearer-before-body and reader/writer denial
  loops, strict model checks and documentation-union assertion. The v1 parity
  matrix remains intact; SQL resources use their separately documented full URIs.
-10k export exceeded the1s read lease while constructing DTOs under full coverage.
  It did not fail import or corrupt state. Move get/list/export DTO construction
  after releasing the coherent SQL tuple snapshot; add a mechanical active-reader
  assertion during decoding. No deadline or budget is relaxed. The two actual10k
  fixtures and count/byte refusals remain required with unchanged budgets.
- One /management legacy→indexed→legacy→indexed profile case returned indexed MCP
  list_run_reports HFAPI009 'metadata query failed'. Same-file focused replay
  immediately passes2cases in25.29s. Original reason is not inferred; a separate
  read-only diagnostic is repeating the owned profile and inspecting error mapping.
  No retry, timeout relaxation or exception bypass has been added.

Corpus patch .scratch/dbj-002-wire/.wire-corpus.patch SHA256
823b1e9e9b4a6c3c1399c2c8c2046a3d06ed3975ba58d33f2354517bc60e6e64 is
integrated in exactly4test files. Independent final7-file Python649pass72.48s,
6-file browser differential2770pass7.95s; types/lint/format/generation checks pass.
Failed child corpus attempts remain: missing supporting source collection error;
Ruff branch limit repaired by helper extraction (no suppression); sampling-pressure
1failed/647passed72.90s. Keep the fixed2000negative budget and preserve explicit
old transaction_ids=[None] plus new uniqueness/version/hashing/grace/retention cases.

Primary corrected11-file cohort command: `rtk uv run --locked --extra server
--extra mcp pytest tests/unit/test_library_state.py tests/unit/test_library_api.py
tests/unit/test_library_privacy.py tests/unit/test_rest_security_gate.py
tests/unit/test_json_encoding.py tests/unit/test_web_wire_corpus.py
tests/unit/test_read_visibility.py tests/unit/test_redaction_fastpaths.py
tests/unit/test_indexed_body_encoding.py tests/unit/test_web_wire_integration.py
tests/unit/test_sanitized_json.py -q` passed764 in78.40s. Whole-project Pyrefly
attempt13:0errors/30existing suppressions/75existing warnings. Ruff and diff-check
clean. Root API/models/wire source pins are unchanged by these test/service fixes.

Next review profile diagnostic, run fresh final strict gate attempt3 against a
new frozen source manifest and require every layer to pass. DBJ-002 remains
in_progress; do not commit/accept or load DBJ-003 until the gate succeeds.

### Profile failure diagnosis and required narrow read-preservation fix

Three unchanged owned profile-transition repeats pass2cases each in21.38/21.49/
21.73s (.scratch/dbj-002/profile-diagnostic/repeat-{1,2,3}.log). An ignored diagnostic
then proves a deterministic latent cursor defect: a valid random MAC encoded in
URL-safe Base64 can match the recognized hf_ credential shape. Service list_reports
succeeds with that cursor; the actual /management MCP list_run_reports returns
HFAPI009 at app.py indexed_payload/is_sanitized_json. The test found a valid key at
candidate1307 and stores only booleans/key hash/class+stack loci in
.scratch/dbj-002/profile-diagnostic/cursor-shape-repro.json; no token values.
The diagnostic passes1 in7.38s and proves all14tools/resources/prompts boundaries.
It matches the failed gate symptom but the original key/cursor was not retained,
so do not claim proof of the original attempt's exact cause.

Required fix stays within stage1-read preservation: emit URL-unreserved '.' instead
of '_' in the same bounded opaque token; accept either full canonical encoding
under unchanged body format1/MAC/scope, reject mixed/padded/malformed/tampered input.
No privacy checks, limits, timeouts or retries are relaxed. Existing clients allow
opaque printable cursors. ADR167/API/INV024 document this refinement. Isolated
owner library_tests edits only indexed_queries.py and a new deterministic transport
regression; root owns contracts and integration. Its source module is audited as
indexed.response, so after reviewed integration refresh its wire pin and generated
source identities. No durable archive format, new dependency, tool or host right.
Gate3 is held until the deterministic defect and regressions are resolved.


### Cursor integration and strict gate attempt3

Integrated the narrow indexed cursor refinement and deterministic regressions:
`services/indexed_queries.py` SHA256
6598f8acd969dc8f3e889f18f88cf9d8270f5d007979f824d43129c2f1e3a21e;
`test_indexed_cursor_privacy.py` SHA256
ce637bd5351d7ad83b7cbb18f01310ec666c27b40da6b7adb8b1a773bc9524fb.
Tests use fixed actual HMAC keys and identities, not a MAC mock or random search.
They exercise actual /management REST/client and all14MCP tools, legacy decoding,
canonical malformed-input refusal and unchanged privacy boundaries. Independent
new12cases pass9.30s; broader current-source overlay87pass63.56s. Initial child
failures were a fixture padding-remainder assumption and duplicate-conftest
collection; corrected without product relaxation. Main integration result is
93pass34.73s; log `.scratch/dbj-002/cursor-main-integration-attempt-1.log` retains
that result but no standalone command header. The exact newer regression command
and result below supersede the reconstructed command for acceptance evidence.
Wire cursor patch SHA256
253c902afc10412e1571cd5375e8b778172a65aa7b9931ebd4a2a594242f5727
updates only audited source pin/generated identities. Wire121Python39.33s,
browser2770differential6.19s, types/lint/format/export225 pass independently;
main wire export agrees. Pre-gate main types0errors/30existing suppressions/
75existing warnings, format1080files, lint and docs221human/32helpers pass.

Strict gate attempt3 runs the exact attempt2 command above with the output suffix
changed to `package-gate-attempt-3.log`. Its1005 source inputs are frozen in
`.scratch/dbj-002/gate-inputs-attempt-3.json` SHA256
217d33cb77098184a904fce53bdce5ea2f0edd8555ec3823c21284ac35098dc1.
Agent records are excluded so actual evidence can be maintained during validation.
Pre-gate824local links resolve; report SHA256
1cc4abd6c7057c33807a58748058ead698fd9f93c53a006ba001bd61e36019a8.
Document disposition report SHA256
d84ae77d1997cd4bd49606c6e826d1a22e7242ab4f67a4e164a3498836f010e1.
The source must rehash unchanged before acceptance. Full offline tests, strict
web/browser/Caddy checks, build profiles and wheel smoke are required, currently
pending. Do not commit/accept or load DBJ-003 before their observed success.


Final read-only independent authority review found no additional current-package
acceptance blocker: guarded CAS/audit/children, immutable heads/history, coherent
bounded export, protected grants/privacy and exact borrowed ownership agree with
the contract. It corrected this record's preserved corpus case to
`transaction_ids=[None]` (not `None`). Future jobs/cutover/restore/UI remain explicit
later-package requirements. Added-human-link/heading review checks23 links with
zero failures; `.scratch/dbj-002/added-human-links-heading-check.json` SHA256
f7d04285cf32e32b2c7996defba07c061aba1874ed61b0c8f006f5b866fee63f.
No human page is retired or consolidated by this package.


### Delivery-boundary privacy finding and gate3 interruption

Independent focused coverage review reproduced a real confidentiality defect,
not a speculative test gap: register a synthetic tag credential immediately
when the real render guard exits, after JSONResponse bytes are encoded but
before the worker result returns to the event loop. The actual HTTP response
was200 and contained the now-registered value. No source was changed for that
proof. Isolated diagnostic script SHA256
7fbdc948a3d88e542089a7a06bfc71b1a3b67be8fc36e2b973c5eee114faed9a;
log1pass6.92s SHA256
ef6c207c21fa17938d2c8058847144d0a02ef0d20a37efbbd42aa5cc0b161554;
evidence `.scratch/dbj-002/resource-delivery-diagnostic.json` in the tests
worktree SHA256
ff734913ab562e635e94c0b1cb1e3925cb75d562e03dc234da52d6a6c7d860dd.
Evidence contains booleans/status, not raw credentials.

Gate3 was deliberately interrupted at52% to fix the demonstrated defect, not
accepted. SIGINT to the exact owned pytest PID2085947 caused a pytest tmp_path
teardown KeyError and left that process waiting in thread cleanup; SIGTERM then
ended that exact process. Its only remaining direct child was its owned Python
multiprocessing resource tracker. No broad process kill or host/service action.
The retained gate log remains `.scratch/dbj-002/package-gate-attempt-3.log`.
No full-suite/build/web acceptance is claimed from the interrupted run.

Root fix adds a private prepared response with a RedactionSnapshot captured under
the encoding guard, then checks it after the worker await before returning the
response. All8resource adapters share this boundary. It matches the existing
indexed-read publication check, retains the actual encoded bytes, and holds no
registry lock across async/network waits. A changed registry returns503/HFAPI009,
not a rewritten resource. Save may already be committed when presentation is
withheld; the SQL version/audit remain the authoritative outcome. New deterministic
read/write/export delivery regressions are assigned to isolated test ownership.
Initial Ruff found Callable should be type-only; corrected without suppression.
Targeted API types0errors and format/lint pass. Refresh audited API source identity,
complete regressions/docs and restart a freshly frozen strict gate before acceptance.


Post-fix process verification confirms gate shell, pytest and resource tracker are
all gone. Whole-project types attempt15:0errors/30existing suppressions/75existing
warnings. Documentation check first invoked the system Python and failed with
missing markdown_it (exit1); rerun via the locked development environment passes
221human documents/32helpers in `.scratch/dbj-002/pre-gate-docs-4.log`. No package
was installed globally. Source-only regression and new delivery tests are pending.


Post-delivery-fix main regression command:

```bash
rtk proxy uv run --locked --extra server --extra mcp pytest tests/unit/test_library_state.py tests/unit/test_library_api.py tests/unit/test_library_privacy.py tests/unit/test_indexed_cursor_privacy.py -q > .scratch/dbj-002/delivery-fix-regression-attempt-1.log 2>&1
```

Observed96passed in28.21s, exit0. This exact command is recorded at execution;
it does not include the new isolated delivery regressions, still pending integration.


Delivery regressions integrated after patch review: isolated additive patch
`.scratch/dbj-002-tests/.scratch/library-delivery/privacy-handoff.patch` SHA256
3d29212efcd79fe0afb7a366846b21b0afffbec3affe7e5ca13260640d069164,
updated `test_library_privacy.py` SHA256
3f08e43e661c097d0379596ee685ef5225c5eb23ff2cc9f4538260c0fbc2a5bc.
Independent28passed20.25s, types/format/lint/diff clean; no failed attempt in this
new cohort. Log SHA256
cc3427495993fdece27310c38f938a6b207ea18263ee4e804b223276c354cd0e.
All8routes exercise native JSON encoding plus a separate registration thread
before the real worker future returns. Every response refuses503/HFAPI009 with no
secret bytes, redacted DTO, success envelope or receipt. GET rows remain unchanged;
Save/remove/policy/import verify the exact completed SQL outcome despite withheld
acknowledgement. This proves the boundary without a network-held registry lock.
Main reruns the exact preceding96-case command with the additive tests, output
`delivery-fix-regression-attempt-2.log`; result pending. API source hash under test
b223522952008cdd2520074ff4db970da0476ef9bd60d959ed5362bb50b4084a.


Wire handoff patch integrated in exactly3files (wire_audit, generated JSON/TS),
SHA256d9d34d11dfb028f1d9b87026161b40546a135ab5cfea22d31d34d268322ecec0.
API support copies are excluded. Pure semantic identities and semantic-audit.ts
are unchanged. Independent121Python42.57s, browser2770differential7.59s, frontend
types/format/lint/generation225 pass. Root export invocation first used nonexistent
`scripts/export-wire.py` (exit2); corrected to the actual indexed gate command
`scripts/export-web-contracts.py --check`. Both attempt logs are retained. Main
format/lint pass and whole-project types attempt16 passes0errors/30existing
suppressions/75existing warnings. Strict gate4 will start after the main combined
regressions and corrected wire export finish successfully.


Main combined delivery-fix attempt2 passes104 in31.69s, exit0. Corrected audited
wire export passes. Strict gate attempt4 now runs the exact owned environment/
strict gate command above, output `package-gate-attempt-4.log`, exec session85649.
Fresh1005-input manifest SHA256
068d0347c204f35afcad6389d099e54fbb35adf06cd7b2d324c1e257d81b45d6.
Its source cohort is frozen; only agent evidence records may change during the run.
All required layers remain pending until the actual final gate exits successfully.
Updated12human-document dispositions with current hashes are retained in
`.scratch/dbj-002/document-dispositions-attempt-4.json` SHA256
4d86029a3b5548c2cf649bd5d8c2b7f7800151efdc6302285229a8ab5d5e3ebd. The earlier disposition hashes apply only to their
then-current attempt. No human content is retired; linked examples are exercised
by actual TCP/golden/wire tests. DBJ-002 remains in_progress and DBJ-003 is not loaded.


### Strict gate4 result and optional-MCP inventory correction

Strict attempt4 exits1:2failed/11390passed/52opt-in deselected in1408.80s
(23:28). No build/web/wheel-smoke acceptance is claimed. Original log retained
`.scratch/dbj-002/package-gate-attempt-4.log`. Both failing cases are the optional
MCP REST-role acceptance test (MCP disabled/enabled): its imported route inventory
already includes the new SQL Library routes, but its independent expected-role
classifier strips only /api/v1 and checks only legacy admin lists. Therefore it
wrongly expects bearer access to /api/v2/library/entries, which correctly refuses
403/HFAPI002. Extend that classifier with the independently enumerated Library
GET/POST admin lists, retaining pre-body POST denial, read framing, forbidden
helper checks, real command flow and optional-MCP parity. No production auth,
route, schema or source behavior is changed. Root owns this narrow test edit;
independent read-only review audits other inventory consumers before gate5.
Run the actual MCP acceptance/security, REST inventory, profile transition and
Library API/privacy regression files together before a new frozen strict gate.


MCP inventory correction regression command:

```bash
rtk proxy uv run --locked --extra server --extra mcp pytest tests/unit/test_mcp_acceptance.py tests/unit/test_mcp_security.py tests/unit/test_mcp_security_evidence.py tests/unit/test_rest_security_gate.py tests/unit/test_indexed_profile_transition.py tests/unit/test_library_api.py tests/unit/test_library_privacy.py -q > .scratch/dbj-002/mcp-inventory-regression-attempt-1.log 2>&1
```

Observed129passed91.61s, exit0. Only the independent expectation inventory changed;
production authentication/capabilities are unchanged. In parallel, unresolved
strict-web layers run directly via owned `.scratch/dbj-002/preflight-web.py`,
with exact per-step commands/results in `.scratch/dbj-002/web-preflight/` and its
summary log. This is additional failure discovery, not a replacement for a complete
strict gate. No new plan/task is started while the required package gate is pending.


Independent inventory-consumer audit found no other stale classifier. Exactly one
external consumer imports the REST security inventory (test_mcp_acceptance.py);
its current Library path handling preserves POST pre-body denial and GET framing.
Wire route consumers use complete paths/ids/modes, not /api/v1 stripping. The
legacy61-row parity matrix intentionally remains separate from the8SQL rows, with
securitygate checking their union. Audit SHA256
169485469ff5b6b22efec3059515b3c0bb85e150d8d831e7c742ed92c3ba93ff;
owned primary-checkout `.scratch/dbj-002/inventory-consumer-audit.json`. Initial
read-only AST audit used systemPython3.12 and could not parse3.14except syntax;
rerun through locked uvPython succeeded. No further source change/test bypass.


Direct web preflight passes frozen install, wire225, lint/types, strict fixtures,
auth/functional-driver checks,4085unit and4456component tests with no skipped
tests, production build,16built Chromium cases (45.5s) and Library zoom. The real
API React fixture then fails1/8root-profile browser cases (7pass17.5s): original
models all validated607cases but the browser assertion still expected562. The
expanded hand-authored corpus has601original cases plus6independent golden cases;
retain the exact strict607 and all4incorrect-wire refusals, not a minimum or
IR-derived oracle. Correct only that expectation in web/test/read-api/read-api.spec.ts.
No production/browser implementation changes. Original retained fixture
`.scratch/web-read-fixture-ifm_ki_m/root/browser.log` and BLOCKED.json preserve the
failure. Its API lifespan/listener/browser are drained per api-evidence.json.
Prefix and owned-Caddy validation were not reached by this failed preflight.
A corrected real API root/prefix fixture runs next, then owned indexed Caddy,
before starting full gate5. Initial evidence read guessed browser.log at workspace
root (not found); actual profile-local log was then inspected. An rg search also
included nonexistent test_web_read_fixture.py; actual relevant source was found
progressively, without changing test boundaries.


Corrected real API fixture passes both profiles: root8cases11.7s, prefix8cases13.9s,
no skipped/retried cases. `.scratch/web-read-fixture-laniyow9/SUMMARY.json` SHA256
1a5ea48646574f0b1175450ec43268d78abd2a6a717be3ec81bfad8405d4c3ca.
Owned production-built indexed UI through real Caddy/Basic/API/SQLite also passes
root/prefix; `.scratch/web-read-fixture-a2i4ew4v/result.json` SHA256
20a8fe1ba3d73c7ecb697cb4fc1eb63d7aa67a6ce44e81a99d10508ff5198cd8.
These are source/owned acceptance, not installed/production claims. Exact commands:

```bash
rtk proxy env PLAYWRIGHT_BROWSERS_PATH=/home/tyler/Projects/hfcache/web/.cache/ms-playwright uv run --locked --extra server --extra mcp python scripts/check-web-read-fixture.py > .scratch/dbj-002/web-read-corrected-attempt-1.log 2>&1
rtk proxy env HFCACHE_WEB_INDEXED_RUNTIME_PARENT=/home/tyler/Projects/hfcache/.scratch/dbj-002 PLAYWRIGHT_BROWSERS_PATH=/home/tyler/Projects/hfcache/web/.cache/ms-playwright uv run --locked --extra server --extra mcp python scripts/check-web-indexed-fixture.py --caddy /home/tyler/Projects/hfcache/.scratch/web-005-offline-inputs-6q_nipjw/caddy --certutil /home/tyler/Projects/hfcache/.scratch/dbr-008/functional-nss-tools-1/usr/bin/certutil --browser-cache /home/tyler/Projects/hfcache/web/.cache/ms-playwright > .scratch/dbj-002/web-indexed-preflight-attempt-1.log 2>&1
```

Full strict gate5 now runs the original owned-environment command with output
`package-gate-attempt-5.log`, exec session87259. Fresh1005source-input manifest
`.scratch/dbj-002/gate-inputs-attempt-5.json` SHA256
db2c186ae6be22bc29a1245893c4dad9195396a1e7eb9f9a633d0795d4e2a7f2.
Only source changes since failed gate4 are the two narrow independent test
expectations (MCProle inventory and original-model count). Human/source hashes
otherwise remain current. Rehash every frozen input and require all final gate
layers before completion/local commit or DBJ-003 context loading.


Strict gate5 full Python result:11392passed/52opt-in deselected in1420.14s
(23:40), no failures. uv build and locked base/server/server+MCP wheel
installation/import/help/version profiles also pass. Strict frozen web install
and225-definition generation pass; remaining lint/types/browser/API/Caddy/build-
smoke layers are still running in session87259. This checkpoint is not task
acceptance; retain the frozen source and wait for the full final exit.


### Final acceptance and local delivery (2026-11-11 18:27 UTC)

The required strict gate5 exits0 with `all checks passed`:

```bash
rtk proxy env HFCACHE_WEB_INDEXED_CADDY=/home/tyler/Projects/hfcache/.scratch/web-005-offline-inputs-6q_nipjw/caddy HFCACHE_WEB_INDEXED_CERTUTIL=/home/tyler/Projects/hfcache/.scratch/dbr-008/functional-nss-tools-1/usr/bin/certutil HFCACHE_WEB_INDEXED_RUNTIME_PARENT=/home/tyler/Projects/hfcache/.scratch/dbj-002 PLAYWRIGHT_BROWSERS_PATH=/home/tyler/Projects/hfcache/web/.cache/ms-playwright scripts/check.sh --require-web --with-build > .scratch/dbj-002/package-gate-attempt-5.log 2>&1
```

Observed results: lock/sync,225audited transport definitions, whole-project format/
lint/types(0errors,30existing suppressions,75existing warnings),221human-document/
32helper alignment,11392default tests with52opt-in deselected in1420.14s, build,
all3locked wheel profiles, frontend lint/types/strict/auth/functional-driver checks,
4085web unit/4456component tests with required coverage and zero skipped tests,
production build,16built Chromium cases45.4s, actual browser200%zoom/320CSS checks,
real HTTP/API React root8/prefix8cases11.6s each, owned production-built indexed
UI through Caddy/Basic/API/SQLite root1case24.7s/prefix1case24.9s, and16installed
wheel/CLI/catalog smoke tests49.37s (11428deselected). No installed-production,
NFS, Hub or host-security acceptance is inferred from these source/owned checks.

Final full log SHA256
9b17c4fcc9346e20bca78c1faffdb7922b130b859975fa16fc986118c87d58bc.
Frozen manifest SHA256
db2c186ae6be22bc29a1245893c4dad9195396a1e7eb9f9a633d0795d4e2a7f2.
Post-gate verification finds1005unchanged inputs, zero added/removed/changed files;
`.scratch/dbj-002/gate-inputs-verification-attempt-5.json` SHA256
5407447e2e4f69c99c8ded0eaf373e96f3c7cd0c6704e9c256451cdc2986bbeb.
Agent evidence records are deliberately excluded, not product/contracts/tests.
Actual gate React evidence `.scratch/web-read-fixture-8g83g978/SUMMARY.json`
SHA2562a4a0763201e20948d3783b8b7d625256f6d34b83ea5f34cb0162b6eea605fed;
Caddy evidence `.scratch/web-read-fixture-8ibykzj7/result.json` SHA256
a4240a098b662231bd837377f89c6e6252e3f12d598d0459a182899438263de2.

All failed/interrupted strict logs remain with exact original results above:

| Attempt | SHA256 |
| --- | --- |
|1 interrupted|2a1f21d98bdee0a5f259ccc68dac3806697cde9410d11be5a59f28c1108e48d2|
|2 failed|9e1ccd0f11088737e1b58d5e218cbbe38565fce8b9f51bee59add5a8d4fc7361|
|3 interrupted|fc20fdc92f954069a29a5603782bb14bde2b2970f1c1abfff93d76a02db62880|
|4 failed|24772370a4b2471ef0cf7cf21d0904b857d0c4c065a0262b2a168e2a0aab7c7b|

Twelve human pages are updated (configuration,API,CLI,server,security,schemas,
database runbook,development,web editing,invariants,ADRs167/168); no human or agent
history is retired/consolidated.824local targets/23new link-heading checks and
actual TCP/golden/wire/browser examples pass. Current human disposition report
SHA2564d86029a3b5548c2cf649bd5d8c2b7f7800151efdc6302285229a8ab5d5e3ebd.
INV002/024/025 and ADR167/168 are enforced/amended; four prior migration checksums,
archive publication data/global mutation exclusion and fourteen MCP tools remain.
No new runtime dependency or permission is introduced.

Delivery is one coherent local commit on main, based on08ae50b, with no push,
release, deployment, production-data access or schedule activation. The profile
is still unselectable. SQL intent overlay, exact original import ledger, durable
jobs/workers/recovery, scheduler drain/disabled migration, fenced backup/restore/
downgrade and actual new browser workflow remain required later packages. Existing
legacy protected recovery/history/helper instructions remain valid. Separately
authorized operator transitions remain required for rollout and live schedules;
source/owned fixtures do not authorize them. Stages3–5 remain draft.

Interruption handoff: DBJ-002 accepted; selector advances only to DBJ-003. Commit
this green package, then read only that next eligible task and its progressive
context. Stage2 remains active and unaccepted until all required packages and
integrated acceptance complete. Do not infer job admission, runtime selection,
worker execution or restore safety from this configuration-resource acceptance.
