# DBJ-003: Implement transactional job admission and idempotency

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-002](dbj-002-authoritative-configuration.md) |
| Owner | Codex, authorized stage-2 execution |

## Outcome

Make acknowledgement mean a complete, durable and recoverable job exists.

## Required context

DBJ-001/002; legacy operation receipt/idempotency tests; current principals/route normalization; SQLite ownership service; `docs/api.md` and job contract.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Add jobs, job_items, immutable command specifications, admission bindings, events and compact terminal-history/tombstone records with schema/version validation.
2. Atomically persist authorized intent, relevant configuration/target versions, idempotency digest, public job ID and initial event before returning acceptance.
3. Implement same-key/same-body lookup, same-key/conflicting-body refusal, safe active-work coalescing and finite admission capacity without evicting unresolved bindings.
4. Keep read/list/detail/history queries indexed and distinguish principal attribution, whole-library reader visibility and secret-free audit data.
5. Define retention separately for verbose events, terminal summaries and idempotency/legacy fences. A missing historical key cannot become an implicit fresh admission.
6. Do not implement a second in-memory authoritative queue or depend on an external message broker; runnable state is selected from committed records.

## Acceptance criteria

- A crash before commit creates no acknowledged job; a crash after commit/lost response returns the same job on retry.
- No replayable job contains tokens, arbitrary local paths or unapproved execution authority.
- Admission survives restart and does not depend on a Python callable retained in RAM.
- History expiration cannot resurrect a previously closed submission identity.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update API/CLI/job references with durable acceptance, idempotency and retention semantics. Explain normal duplicate handling without requiring users to manage raw tracking keys.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

The procedures below define required acceptance. Executed focused results are recorded
here and below; package acceptance still requires the final repository gate.
Use real SQLite/process/storage boundaries where the procedure requires them; mocks
do not prove those properties. Full details are in the
[testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Required procedure | Result | Evidence |
| --- | --- | --- | --- |
| Unit | Test canonical digests, uniqueness, authority snapshots, malformed specs, retention and state transitions. | pass, focused | New identity/model/native-schema/state suites plus 1270-test affected cohort; exact commands and retained logs below. |
| Integration | Inject failures around each admission transaction boundary; restart real DB-backed services and race duplicate submissions. | pass, focused | Actual SQLite/process crash exits73/74 and admission races in test_job_state.py; predecessor wheel refuses schema6 unchanged. |
| Functional | Submit identical/conflicting requests through authenticated REST and API-backed CLI, lose acknowledgements and verify stable job identity. | pass | Real TCP REST16pass and fresh-process CLI2pass119.49s at root/prefix; lost acknowledgements, conflict and stopped-owner DB reopen preserve job IDs/frozen intent. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | pass | Eleven human pages updated, no retirement;221human/32helper links/headings/alignment,145doc/example tests and6concrete jobs forms pass. Exact commands/dispositions below. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | pass | Strict attempt1 exit0;12016backend/4222web unit/4593combined/16Chromium/16wheel-smoke;1025frozen inputs unchanged. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated on clean main464d36c after accepted DBJ-002 strict gate5 and its local
commit. Only this next eligible task is loaded; later task context is not loaded.
Root owns schema/service/model/API/CLI implementation and current human contracts.
Independent read-only legacy identity/retention and failure-test reviews run before
any isolated test/wire assignment. No concurrent source writers share this checkout.

## Completion evidence

Accepted2026-11-11 against predecessor464d36c and frozen1025-input manifest
8c984562bc39538d8fe9c7a3544a26ff9339c0e17e573aca4d3f26edb6010731, rehashed unchanged.
Strict gate attempt1 exits0, log2955079790c134d2ab9a76a8ef5515a6e7f6742ad89d9f24808b52ea9713afb8.
Actual SQL/process/TCP/fresh CLI lost-ack/conflict/restart and predecessor-refusal
criteria pass. Eleven human-page dispositions, links/headings/examples and all
invariant/ADR amendments accompany this coherent local commit. Full exact results,
failed attempts, commands, artifact identities and required execution handoff follow.
No source checks remain unperformed for this admission package. No deployment,
publication, live schedule or production outcome is claimed. Worker execution,
recovery, cutover/restore and integrated UI remain required stage2 work; DBJ004 next.
Stages3–5 remain draft.


### Plan and initial contract review

Review INV002/006/024/025 and ADR168 with affected109/114/115 legacy namespaces,
current jobs/API contracts and the stage2 authority reference. Preserve all five
accepted migration checksums; append normalized jobs/items/specifications/bindings/
events and compact history/fences on the sole FULL-durability controller owner.
Separate canonical caller-request digest from frozen execution-intent digest.
Matching idempotent observation precedes current config/capacity checks. New-key
coalescing must have its own principal binding and exact frozen scope/versions/
policy/authority agreement; never coalesce merely by display name or conflate an
already resolved moving-ref execution with a fresh upstream request.

Schema/service planning will freeze coherent validated Library versions outside
short SQL leases, then prove exact current heads/policy/authority and complete
selection membership in the atomic admission transaction, or use an equivalent
bounded atomic capture. No external I/O, retained Python callable queue or broker.
A new public jobs-v1 namespace is mandatory: legacy terminal expiration actually
removes receipt+result with no surviving binding, so absence cannot prove fresh
admission. Preserve legacy namespaces/closures and refuse unsafe compatibility
admission rather than infer an executable body. Durable specs use strict required
schema versions, closed typed commands and no caller paths/credentials/bootstrap.
Retain compact bindings/history fences separately from verbose event retention;
finite count/byte pressure refuses instead of evicting unresolved evidence.

New admission privacy covers raw keys, normalized requests and frozen raw values,
not only their digests, under the registry fence through actual COMMIT. Responses
carry a registry snapshot through worker-to-handler handoff. Existing duplicates
remain observational; no raw key/token is persisted. Preserve stable Basic subject
and bearer-class separation while domain-separating from every legacy key preimage.

Independent test design requires actual child-process exit immediately before
native COMMIT and after native COMMIT/before acknowledgement, followed by fresh
process reopen. Race duplicate/conflicting admissions through ONE owner, test
capacity with matching retries, Save/admission snapshots, current-policy-independent
lookup, permanent expired-history fences, malformed/secret/unauthorized specs and
actual authenticated REST/API-backed CLI lost-response/restart journeys. Existing
Basic namespace goldens and real socket/lost-ack fixtures are reused progressively;
same-process exceptions alone cannot claim crash durability.

Next inspect bounded selection/command and CLI seams, settle the concrete typed
request/spec and service API, update affected contracts first, then implement and
assign isolated tests/wire ownership. Record final source boundaries before tests.
Runtime authority selection, workers and scheduling are not implemented by this
admission package; their later required work remains explicit. No production data,
archive initialization, host/security/schedule change, push or deployment scope.
Project TokenSave context-call budget is consumed/near its five-call limit; reuse
existing context and targeted rg/reads without exceeding it.


### Concrete snapshot and first source boundary

Independent review accepts coherent snapshot plus complete guarded commit as
atomic capture. Freeze managed bare repository IDs across all nonremoved entries,
including disabled entries/types; dependencies are warnings, never an execution
closure. Compare exact eligible membership and every selected aggregate/version,
policy and protected default target/archive/authority, not projection generation.
Current Library child tables disallow UPDATE/DELETE but permit additional child
INSERTs. Close published aggregates with an appended migration and move current
head publication after child insertion; do not alter the accepted migration5.
Retain a defensive aggregate comparison in admission's CAS.

Initial callable adapters are Sync and saved-intent Plan only; other closed
commands refuse until their typed adapters are implemented. Plan has a global
execution record with zero transfer items and still freezes selected scope, so
it cannot fabricate transfer/publication phases. Sync has one item per selected
enabled entry. Current profile remains unselectable. New strict job_models.py
specifies requests, frozen intent, attribution, headers/items/history/acceptance;
DAO/client verify intent content digest outside Pydantic presentation hooks.

Isolated identity patch integrated after review, exactly job_identity.py and
its test. Patch SHA256
a7c1d8c3757eaaabe86b88ec3d5670a1253a7c06dd6acdbedb5e63a823e7c6a8;
source SHA256ce78ebc6e67c2290a9a45fc522f984a2313af9834a96ff0cdc75d77563313c3b,
test SHA256c75c256dff109c1cd75486fefa628c86c8329ea326bdef4a021707aee12a428d.
Final42pass1.47s, types0diagnostics including warnings, Ruff/diff clean. Earlier
38pass/1fail was an empty-string containment assertion, repaired; deep-recursive
fixture inference warnings were repaired by typed list construction, no suppression.
Helper byte domains/length framing are independent-golden tested; source performs
no registry/SQL/credential decisions on successful paths. Existing classified-error
construction uses the shared redactor. No raw key is persisted.

Fresh isolated test owner owns only test_job_models.py initially; typed client
owner owns only client_jobs.py/test_client_jobs.py with main models as unowned
support. Root owns schema/service/API/CLI and all human contracts. Initial rg
attempts included nonexistent selection.py/client_cli.py/synchronize.py/read_config.py;
actual files/functions are rediscovered with rg --files: services.commands._select,
sync.py,cli_client.py and server_config.ReadIndexConfig. No source changed from
those failed discovery commands. No next task context loaded.


### DTO, native schema and client checkpoints

Independent model tests expose a real Pydantic Literal strictness defect: False
and0.0 were accepted as exit code0. Use a strict integer plus the documented
classification set, not equality-based Literal coercion. Client review also found
an ASCII-only link constraint would reject supported raw Unicode root prefixes.
Keep bounded raw JSON link identity and use trusted adapter uri_path/explicit
client path comparisons. Final162model cases pass0.87s; only owned model test
file integrated, patch SHA256
9cb3243254677d19c8ec5b0e5c0e1108c6a434d11b73a074a8ed8db2a4d378f9,
test SHA2569edb7ac917cd4606a8b4cd9487a387cfe82cba691a806dbce6ef04e06d722ceb.
Initial failures retained: one bare-selector test assumption; two actual bool/
float exit-code defects; test style/frozen-assignment typing fixes. DTO digest
content verification belongs to controller/client, not a crypto presentation hook.

Root initial291-case identity/model/Library/privacy cohort passes15.11s, before
the final explicit Library head update/insert refinement. Initial root types for
job_state/library_state/job_models pass0errors. Initial Ruff findings were import
ordering/unused import, constants/default instantiation, positional helper size
and long SQL literals; corrected with keyword inputs/constants/formatting, no gate
relaxation. First temporary smoke collection failed because an ignored .scratch
module did not inherit the test package path; rerun supplies explicit owned
PYTHONPATH. No admission success is claimed from that failed collection.

Append migration6 with JOB_SCHEMA; all five accepted checksums remain unchanged.
Native deferred reciprocal admission seals make incomplete graph COMMIT fail.
Initial event validates command/count/policy/scope metadata against its job/spec.
Permanent identity guards cover INSERT OR REPLACE without changing SQLite's
recursive_triggers setting. Accepted Library policy/version/audit/owner/head and
children receive append-only replacement/seal guards. Library publication now
writes children before heads, using UPDATEexisting/conditionalINSERTnew so strict
head replacement guards retain legitimate saves. A native latch defect discovered
in review was corrected: cancellation clears only with terminal classification,
never while active or after terminal outcome.

Final isolated native169pass11.55s; corrected migration6/Library overlay422pass
31.33s, types0diagnostics, Ruff/diff clean. Integrated2file schema patch SHA256
fe96614e69d0157b72d766e6cd412eb3bd46bee5960f331d597444df4cc55435;
source b5a902f2ed56642ea62d3302c9d664cb6954fa2f71f26d55e22884f9d6fcd1d3;
test6e231a26e07bab02d8ffcd7500d22f1ce2875b438575509746fc319125a0845a.
Earlier169case predecessors/140/111counts are chronological, not final acceptance;
failed SQL setup formatting, lint/type and first-event fixture style attempts
remain in the isolated .schema logs. Primary six-file native/model/identity/
Library/privacy/read-database cohort passes538 in29.43s on migration6.

Typed client patch integrated only client_jobs.py/test_client_jobs.py, SHA256
fa3bcdb090224eed3aca986aeefd51862b12cd3bd3a01f3842ca5c44823994d3.
Source3f73ffe12075bbbc674bf305e9e522ca8ffbd73c682a687dd56d0f06735716dd;
testf195c419a4e6407c5cc65cbbc71460d9364408661e5f60f70c9d4a66455de067.
Final91focused2.39s,100%statement/branchcoverage(149/42);221client/socket
regressions5.06s, types/lint/format/diff pass. No ApiClient change; first-party
adapter borrows existing four bounded transport seams, preserving one-POST
uncertainty, GET retries and authority. Actual child import forbids server
frameworks and passes. Independent validation JSON SHA256
f2e2e6b1a4d78a61483ee6b7390a8bd05a91ae3f848bbf137e314bfba040889d.
First client failure was test QueryParams comparison (83pass/1fail); test type/
lint findings were corrected. No real server/CLI/full gate acceptance yet.

Root now owns job_state.py SQL admission/observation and is building REST wiring;
client owner moves only to cli_jobs.py/test_cli_jobs.py. Native schema/models are
frozen except genuine failure corrections. Remaining required work includes real
SQL/process admission crashes/races, typed REST/CLI lost acknowledgements/restart,
retention validation, generated wire/corpus/security inventory integration, current
human API/CLI/job/schema guides and full applicable gate. No next task is loaded.


### Independent SQL/process and real transport evidence

Root actual SQLite smoke passes1case4.72s after fixing the ignored test module's
PYTHONPATH. It covers new/same/coalesced Sync, exact detail/history/lookup/list and
Plan with zero execution items. Root broad core integration then passes518cases
24.57s. These are focused results, not final package acceptance.

Independent owned test_job_state.py integrated, SHA256
9ac515c106bdd6841ada8d7080f17733adef0990cc6361fecaa5a0bafaf7cf13;
patch d9d91e7f442b2ee8f6ebb5541e6d0905c753a7a45c8b8f284a3a29c774157662.
Final54pass9.91s, types0errors, Ruff/diff clean. Real child exits73before native
COMMIT and74after native COMMIT/before future acknowledgement; fresh children
reopen the actual file and prove zero versus complete six-table graph/stable ID.
Races:8duplicates,2conflicts,6coalescing,4last-binding and6last-pending contenders
through one owner. Five transaction rollback boundaries, exact membership/version/
policy/managed-ID guards, restart, retained legacy/permanent fences, corruption/
future preservation, actual Envelope retention and native registry-COMMIT fencing
pass. Earlier failures are retained:6test assumption failures/38pass9.27s;
44pass8.98s; expanded1test immutable-target assumption/53pass10.03s. Later root
retention sequencing avoids allocating a range based on a stored sequence counter;
it compares the bounded actual rows instead. No finite budget is relaxed.

Independent test_durable_jobs_api.py integrated, SHA256
8208a50d817a08bc24d399c7fe78a506bf38cd758437e5d4146ae719c5ff4c82;
patch c97f69a19ea7d01c047c21dd05c34fdced6cdb20545385bb7781583fc41731d8.
Final16pass17.04s, types/lint/format/diff clean. Actual TCP root,/management,/é
journeys preserve raw JSON links and encoded Location, all6delivery privacy
handoffs refuse503without leaked IDs/rewritten resources, and lost202response
performs one POST before fresh observation/manual same-key recovery. DB close/
reopen and new server/client retain the ID. Basic/bearer namespaces, reader
visibility, pre-body denial, strict inputs, absent-service503, exact borrowed owner
and mechanical no archive/Hub/helper/legacy runner/store/new-owner access pass.
First5fail/10pass19.67s compared entire SQL including legitimate indexed collector
health changes; fixed assertions target all owned-authority rows exactly. Next
15pass13.33s; added Basic coverage produces final16. Fixture representation masks
owned credentials.12type/8lint fixture findings were corrected, not suppressed.

### CLI privacy, wire integration and current validation

New CLI patch integrated only cli_jobs.py/test_cli_jobs.py, SHA256
8e6db2113a950531f4f7559e65b41654533144d18469f70f2c46544204c91021;
source aec7ed8d4d0628757f9935106cf305876a3239a4b98f5d8b50f4414a80d95b37;
test01042c0f0fb00b1fa2f3565114864a076f0fb0efcc0883f7875c1a8930721e9f.
72focused2.87s/100%statement+branch coverage(139/16),147combined CLI/helper
regressions5.74s and3existing actual HTTP failure cases3.30s pass. Validation JSON
SHA256cd2c3d503ed41c1130fd77b8f86c4dcc28921b19e860c046523240a0115c21a6.
Raw SHA-qualified selectors refuse before connection; fixed v2 paths, no-wait
admission JSON, retained quiet handles and exact read Envelope behavior are tested.

The new CLI exposed a real shared failure-rendering defect: a key registered as a
credential after POST could be reinserted into error JSON/human output. Root now
computes uncertainty from original evidence but withholds unsafe current handles,
redacts diagnostics at output and preserves a safe job ID/server-history path.
No redacted replacement is presented as usable identity. The failing deterministic
privacy reproduction is retained in the client worktree. Initial parent Ruff
import/branch/line findings were repaired with a small evidence helper, no waiver.
Two root registration lines install the new jobs group. Real DB/TCP CLI acceptance
is still running independently and is required before completion.

Wire patch integrated in18owned files, SHA256
8de0aab68d96646fbe439900a066426d61a1e53c3bb246bb4fb8b09877886202;
file-hash inventory99c17bb4a30aa325a3991a3113f8613090f91836c9ded12dd9ea8fb2f333370c;
validation JSON370da63b429f056586dd5ad64b7a10961dd46003e0b80cdd6cd9ff15a69aa4a2.
Exactly three pinned StrEnums/integral exclusive bounds and eight named semantic
ports are supported, with strict JSON original authority only for the new
job_models roots. No permissive hook skip or legacy mode change. Closed
job_acceptance distinguishes raw202 from legacy operation acceptance; legacy
adapters refuse it. No UI job workflow or MCP capability is added. Six routes,
244definitions,729hand-authored originals and2000negatives pass158Python and
2791browser tests; built real API React root/prefix735roundtrips pass with exact
process drainage. An initial71pass source-inventory failure omitted durable_jobs.py;
add its explicit module/constants without weakening equality. Initial style/type
findings are retained in the independent validation JSON. Root audited export agrees.

Two SQL JSON goldens now cover frozen Library intent and admitted events. First
combinedCLI/client/golden run360pass/1fail5.03s exposed that generic archive-file
load uses strict Python mode for the new enum. These service-private SQL shapes
now use their actual JSON decoder in the golden roundtrip, matching existing
private/UI fixture treatment; archive-file parsing is unchanged. Corrected root
CLI/client/golden/actualTCP cohort377pass18.44s. Independent REST/MCP inventory
adds6explicit routes and correct read/write roles, strict request namespace and
bounded documented-table union; legacy CLI/HTTP parity rows remain unchanged.
Root security/MCP/legacyCLI cohort62pass24.52s. One assertion-edit placement lint
finding was corrected by restoring the original Library checks; no check removed.

Main format passes; whole-project types0errors/30existing suppressions/75existing
warnings; docs221human/32helper alignment; wire244source check passes. One import
ordering finding after CLI registration is fixed. An affected22-file cohort is
running (.scratch/dbj-003/affected-main-attempt-1.log), then actualCLI/predecessor
compatibility evidence, final links/examples/dispositions and a frozen strict gate
are required. A retained previous accepted wheel (not a published/installed claim)
is under .scratch/dbj-003/predecessor; actual old-reader refusal is being tested.
Current selector remains DBJ-003; stage2 remains unaccepted, stages3–5 draft.


### Current affected cohort and predecessor binary drill

Main's exact22-file affected pytest invocation in
.scratch/dbj-003/affected-main-attempt-1.log passes1270tests127.41s, process0.
It includes every new job suite plus current Library/database/privacy, wire,
security/MCP and legacy CLI adversarial coverage. This supplements, rather than
replaces, the final gate. A mistaken interruption-tail command used a nonexistent
nested DBJ-003 path; the canonical task remains this file and no write was lost.

Owned actual predecessor-format drill passes2026-11-11T20:27:43Z:
`rtk proxy .venv/bin/python -I .scratch/dbj-003/predecessor-format-drill.py`.
Retained wheel SHA256e32b458c7fa562b385e86b9aa74d8fbcff7a3c9a6e30c7e12eed3f6779f77ead;
its read_database.py413148aa1c2a155719c300a3f26c0aaab3e65a889638dfba31e94fae3017e806
and library_schema.pyc81f7c135e708e96b95ca9dd0478b17230ff7996be511be950c0b6826fe64264
match actual predecessor Git464d36c exactly, and contain no job_schema.py.
The isolated -I child asserts both imports originate inside that wheel; its real
five-migration ReadIndex refuses current schema6 with HFAPI023/domain exit20
(expected-refusal child0). Python3.14.6/SQLite3.53.1. Logical rows, sqlite_schema
and PRAGMA identity remain identical, digest
ea0054ca24735bb1c43c881950b26cbfc9737e6c037c83280a0337d5ff2679c0.
Current owner reopens the same queued Sync with one job/spec/item/binding/event/seal.
Fresh archive UUID7e41eba1-3e92-416e-9cee-e23715eb302d is owned fixture metadata;
its unavailable archive directory is never created or accessed. Evidence
.scratch/dbj-003/format-compatibility-20261111T202740Z-31dd387a/evidence.json
SHA2569eeb61935d9c6ce2467b9597711eb177cc1082659a2bc47fe258b692063876ec;
summary .scratch/dbj-003/predecessor-format-drill-summary.json records exact three
child commands, runtime and provenance. Reproduction script SHA256
1378fb89d611586413d68463d38cdd684dea851bff50ec897918a3940132ee73.
First attempt guessed a .sqlite3 suffix and failed before the predecessor child;
its fixture/log are preserved, then corrected to the owner's database_path.
This proves local unpublished predecessor refusal, not deployment, published-wheel
compatibility, safe downgrade or restore. Those barriers remain required later.


### Frozen strict gate attempt1

Independent read-only service/retention audit finds no concrete defect: matching
bindings are read before Library capture, DTO validation occurs after leases,
retention validates complete known evidence outside leases and native seals plus
process/race tests cover admission. Its explicit limitation remains that terminal
retention uses validated native fixtures; worker/publication/recovery are later
required packages, not inferred from these admission tests.

Main affected cohort exact command:
`rtk proxy uv run --locked --extra server --extra mcp pytest tests/unit/test_job_contract.py tests/unit/test_job_identity.py tests/unit/test_job_models.py tests/unit/test_job_schema.py tests/unit/test_job_state.py tests/unit/test_job_wire.py tests/unit/test_durable_jobs_api.py tests/unit/test_client_jobs.py tests/unit/test_cli_jobs.py tests/unit/test_models.py tests/unit/test_wire_contracts.py tests/unit/test_web_wire_corpus.py tests/unit/test_web_wire_integration.py tests/unit/test_json_encoding.py tests/unit/test_sanitized_json.py tests/unit/test_rest_security_gate.py tests/unit/test_mcp_acceptance.py tests/unit/test_read_database.py tests/unit/test_library_state.py tests/unit/test_library_api.py tests/unit/test_library_privacy.py tests/unit/test_cli_operations_adversarial.py -q`
(log .scratch/dbj-003/affected-main-attempt-1.log;1270pass127.41s).

Final real CLI fixture copied/reviewed into primary as
 tests/unit/test_durable_jobs_cli_functional.py, SHA256
737e471f4a2fdda48ac246b218e9fa2a947b51158130e3b58195fd748ebebfd8.
Ruff/format clean. Its preceding root/prefix run2pass92.53s; final run adds actual
HFAPI012/409 same-key/different-body preservation and is running independently.
The strict gate includes that exact final file, not the preceding version.
Initial in-process CliRunner failed because daemon logging correctly forbids
per-request reconfiguration; every command now uses a fresh actual OS CLI process.
A fixture used model_copy(maximum_revisions=7), bypassing the supported3/5 model;
SQL correctly refused HFAPI023. Corrected fixture constructs validated policy5,
with no production source or contract change. Both failed attempts remain retained.

Read-only documentation review found one actual ambiguity in docs/cli.md's old
unqualified receipt/Hub paragraph. It now explicitly describes legacy commands
and legacy plan; the SQL-only jobs subsection remains accurate. No content retired.
Main format/lint attempt2 pass; final fixture checks pass; docs attempt2 running.

Freeze command `rtk proxy python .scratch/dbj-003/freeze-inputs.py 1` records1025
non-agent source inputs in .scratch/dbj-003/gate-inputs-attempt-1.json SHA256
8c984562bc39538d8fe9c7a3544a26ff9339c0e17e573aca4d3f26edb6010731.
Only canonical execution records remain editable during the gate.
Exact strict command:
`rtk proxy env HFCACHE_WEB_INDEXED_CADDY=/home/tyler/Projects/hfcache/.scratch/web-005-offline-inputs-6q_nipjw/caddy HFCACHE_WEB_INDEXED_CERTUTIL=/home/tyler/Projects/hfcache/.scratch/dbr-008/functional-nss-tools-1/usr/bin/certutil HFCACHE_WEB_INDEXED_RUNTIME_PARENT=/home/tyler/Projects/hfcache/.scratch/dbj-003 PLAYWRIGHT_BROWSERS_PATH=/home/tyler/Projects/hfcache/web/.cache/ms-playwright scripts/check.sh --require-web --with-build`
Log .scratch/dbj-003/package-gate-attempt-1.log. It must finish successfully and
all frozen inputs must rehash unchanged before acceptance/local commit/DBJ004.
No later task has been loaded or activated. No deployment/production/publication
or schedule activation is authorized or performed.


### Final human-documentation dispositions and checks

Independent review and corrected legacy wording recheck pass. Update11human pages;
create/consolidate/remove/retire0. No agent/history/provenance material is retired.

| Human page | Disposition and reason |
| --- | --- |
| docs/jobs.md | Update atomic admission, frozen scope, exact coalescing, budgets and retention. |
| docs/api.md | Update six explicit resources, roles and durable202 semantics. |
| docs/api-client.md | Update typed client, uncertain acknowledgement and fresh discovery. |
| docs/cli.md | Update jobs grammar/flags/outputs/recovery; qualify legacy receipt/Hub behavior. |
| docs/server.md | Update exact borrowed owner, finite limits and unavailable profile. |
| docs/database-operations.md | Update authority preservation and validated bounded retention. |
| docs/schemas.md | Update migration6, native admission seals and two JSON goldens. |
| docs/security.md | Update separate principal/key/request/spec identities and privacy fences. |
| docs/development.md | Update focused SQL/process/TCP validation and proof limits. |
| docs/invariants.md | Refine INV025 atomic capture and permanent evidence requirements. |
| docs/adr/decision-168.md | Amend snapshot/namespace/native-seal rationale, retaining identity/history. |

Retain legacy recovery/consumer guides: no runtime authority cutover or execution
changes in this package. Scoped reciprocal ADR relationships remain valid; no new
architectural identifier, dependency or MCP capability is needed.

Exact checks:
`rtk proxy uv run --locked --extra server --extra mcp python scripts/check-docs.py`
passes221human documents/32helpers, including rendered local links/headings;
log .scratch/dbj-003/human-doc-review-links-final.log. Root's post-correction
.scratch/dbj-003/docs-attempt-2.log also passes.
`rtk proxy uv run --locked --extra server --extra mcp pytest tests/unit/test_docs_alignment.py tests/unit/test_docs_config_contract.py tests/unit/test_runbook_examples.py tests/unit/test_rest_examples_gate.py -q`
passes145tests15.72s; log .scratch/dbj-003/human-doc-review-tests.log.
`rtk proxy uv run --locked --extra server --extra mcp python .scratch/dbj-003/human-doc-review-job-examples.py`
parses all6concrete documented jobs forms and checks SDK syntax/method/request,
with zero command callbacks/transport invocations; log
.scratch/dbj-003/human-doc-review-job-examples-replay.log. Actual executable CLI
behavior is separately proved over TCP, not inferred from parsing examples.
Strict gate attempt1 has passed export/format/lint/types/docs;12016backend tests
selected,52opt-in deselected. It remains running; no acceptance inferred yet.


### Final CLI functional evidence

`rtk uv run --locked --extra server --extra mcp pytest tests/unit/test_durable_jobs_cli_functional.py -x -q`
passes2tests119.49s, root and /management, unchanged frozen source SHA256
737e471f4a2fdda48ac246b218e9fa2a947b51158130e3b58195fd748ebebfd8.
One-file delivery patch094e1303868712f9cffa3a033d856980ccfd9e43967948a2ddb3d44565a93513;
validation .scratch/dbj-003-client/.scratch/job-client/cli-functional-validation.json
SHA256d2b19d5016c421919a8141bf1542381ec5d24e78ad9ea8bfaa6838b50fb96b85
retains exact commands and every failed fixture attempt. Ruff format/check and
Pyrefly all pass,0errors. Root reviewed/copied that exact final file before freeze;
the running strict gate includes it.

Every command uses a fresh real CLI OS process, explicit owned client/token files,
actual Uvicorn TCP and one owned SQLite controller. Both read-profile flags, plain
and JSON admission/read/lookup/history/list, exact server Envelope preservation,
keyset paging and reader Plan/pre-body writer Sync denial pass. Same-key different
selector returns exact HFAPI012/server409 and fresh lookup/detail/list prove no
changed or additional job. One committed202response is physically truncated and
its h11 TCP connection closed; CLI reports HFAPI020 after onePOST, then fresh
lookup/manual same-key retry return the original ID. Stop/join listener and close
old owner before reopening same DB; current Library/policy advance while original
accepted scope/versions/policy remain identical. New key freezes new versions.
No legacy receipt/result, archive access, Hub/helper call, worker, resolved SHA,
transfer event or terminal outcome is produced. Every SQL job remains queued with
one admitted event, and client/token fixtures never consult production paths.
This proves admission/reconnect only; execution/recovery/UI/cutover remain required.


### Required execution handoff

FrozenLibraryIntent deliberately includes the complete managed bare-ID set across
all current nonremoved entries (disabled entries and both types included), selected
Library versions in configuration order, policy version/nonsecret values and
protected authority/archive/default target. Dependencies remain warning metadata
under NG05; never expand them into downloads. A worker must receive those frozen
values explicitly. It must not reload current TOML/Library state for accepted work,
create dummy unselected RepositoryConfig entries, or silently change manifest
configuration/provenance fingerprints to reconstruct managed-ID warnings. Resolve
and persist each item SHA once before transfer; retries use that exact SHA.
Execution/attempt/result/event formats and any engine adapter/fingerprint change
require their next eligible contract and owned tests, not an unreviewed bypass.
Current Plan has zero execution items and selected scope in immutable intent; do
not invent per-repository transfer progress. All commands beyond initial Sync/Plan
remain refused until a deliberate closed typed adapter exists. Actual worker stop,
publication/cancellation/host-effect reconciliation and cutover/restore are not
proved by admission-only fixtures.

Independent CLI evidence also preserves an initial incomplete disconnect-fault
attempt, corrected to physically close the owned h11 TCP connection after one body
byte. The final real lost-ACK case passes; no mock transport claim is substituted.


Strict gate attempt1 backend passes12016tests/52opt-in deselected in1618.56s
(26m58s), Python3.14.6/pytest9.1.1. All new actual TCP/CLI/process/native SQL tests
pass in the complete run. Build, locked installation profiles and strict web/build
checks remain running; backend success alone is not package acceptance.


### Final strict acceptance and local delivery

Completed2026-11-11T21:12:29Z. Exact strict attempt1 command recorded above exits0;
.scratch/dbj-003/package-gate-attempt-1.log SHA256
2955079790c134d2ab9a76a8ef5515a6e7f6742ad89d9f24808b52ea9713afb8.
Results: lock/sync/export244/format/lint/types0errors(30existing suppressions,
75warnings)/docs221human+32helpers;12016backend/52opt-in excluded1618.56s;
build and locked base/server/server+MCP wheel installations; strict web frozen
install/contracts/lint/types/fixtures,23auth sandbox and19functional metadata;
4222unit and4593combined unit/component cases, no skips; production web build;
16Chromium workflows45.7s, actual200% Library zoom/320CSS controls/keyboard/scroll/
pagination with sandbox enabled and process absence after close; real API/React
root/prefix fixture; owned production-built indexed Caddy/Basic/SQLite acceptance
(.scratch/web-read-fixture-w023p5h0);16wheel/CLI/catalog smoke47.19s,12052excluded.
The fixture artifacts preserve process/transport drainage and proof limits.

`rtk proxy python .scratch/dbj-003/verify-inputs.py` exits0:1025inputs unchanged,
no added/removed/changed non-agent source; original manifest SHA256
8c984562bc39538d8fe9c7a3544a26ff9339c0e17e573aca4d3f26edb6010731.
`rtk git diff --check` passes. Root reviews existing-module changes and new/schema/
wire/test deliveries; migrations1–5 unchanged, sixth append-only, no new dependency,
no consumer/publication-engine or MCP capability change. Execution records alone
are updated after frozen validation. Commit locally per current workflow; no push,
release tag, image publication, deployment or production-data access. All previous
failed/interrupted attempts and legacy histories remain retained.

Handoff: select DBJ004 only after this acceptance; read its task and progressively
load its required contracts. Carry the frozen managed-ID/configuration/provenance,
Plan0items and no-current-config execution constraints above. The authority profile
remains deliberately unselectable; migration/restore/downgrade barriers, protected
bootstrap, schedule-disabled migration and complete execution/recovery/UI acceptance
remain required before stage2 acceptance. No later task or stage is pre-accepted.
