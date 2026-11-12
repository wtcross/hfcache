# DBJ-004: Implement claimed attempts and typed worker coordination

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-003](dbj-003-durable-admission.md) |
| Owner | Codex, authorized stage-2 execution |

## Outcome

Execute committed work through a bounded worker protocol while preserving one active archive workflow.

## Required context

DBJ-003; `services/commands.py`, `api/runner.py`, private verifier/executor boundaries, current command locks; architecture C2/C6/C7/C10.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Add short transactional claims with attempt identity, monotonic ownership epoch, heartbeat and lease fields. Retain global mutation exclusion and initial active-work limit of one.
2. Define authenticated internal messages for claim, progress, phase checkpoint, outcome and drain. Bind every message to controller/target/job/item/attempt/epoch and reject stale or out-of-order updates.
3. Move command execution behind the worker seam while reusing existing domain algorithms, preflight and private verifier isolation; workers never open SQL directly.
4. Resolve moving references to exact SHAs once, persist the result before transfer and use the same resolved scope for retries. Freeze admitted configuration rather than reading silently changed intent.
5. Implement bounded command/event payloads, backpressure and worker reconnect without accepting arbitrary commands, executable plans, endpoints or paths.
6. Treat expired lease as suspicion, not permission to replace an NFS writer. Claim recovery requires known termination or the existing exact ownership reconciliation.

## Acceptance criteria

- Restarted controllers discover committed queued work and reconcile active attempts without recreating legacy callables.
- Duplicate/stale worker messages cannot alter another attempt or regress a completed job.
- No job runs outside the existing archive ownership/preflight boundary.
- Worker and public REST/MCP/Hub credentials remain distinct.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update human architecture/security/server deployment references and the jobs troubleshooting section. Explain controller versus executor health without exposing internal protocol steps in ordinary user instructions.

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
| Unit | Test protocol DTOs, tokens/epochs, claim transitions, resolved-SHA persistence and allowed command vocabulary. | passed | Gate3 12379backend tests; native schema/controller136, main core213, final worker/process25, outcome cohort100/finalmatrix76; retained attempts below. |
| Integration | Run real controller/worker processes with interrupted connections, duplicate delivery and controller restart; verify global serialization. | passed | Actual UDS peers, SQLite owner COMMIT crashes, exact ACK replay and surviving original worker across controller SIGKILL;6realprocess cases. |
| Functional | Submit real fixture sync/verify work through the API and restart observers/controllers at safe boundaries; confirm stable job identity and exact scope. | passed | Ordinary-file publication/offline Verify at root/prefix; main worker/process25; REST/client/CLI/MCP348; finalVerify CLI2 and typedclient/CLI169. No production/installed claim. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed |221human pages/32helpers, source/example review and per-page dispositions below; no retirement. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | Strict gate3 exited0:12379backend,4316webunit/4687combined,16Chromium,actualzoom,realAPI/indexedCaddy,3wheelprofiles,16smoke;1055inputs unchanged. Prior failures retained. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Current handoff: DBJ004 accepted after strict gate3 exit0 and unchanged1,055input
rehash; final evidence is at the end. Session76360 and monitor cell71 completed.
All owned checks finished. DBJ005 is next eligible; no task5+ context was loaded
during this package. Preserve the retained schema7 wheel before later builds.

Activated on clean mainb92908e after DBJ003 accepted strict gate1 and local commit.
Only this next eligible task is loaded. Root owns design/contracts and primary source;
three independent read-only inventories inspect exact process/security transport,
frozen Sync/Verify adapters/provenance, and attempt schema/realprocess test seams.
No agent edits primary; isolated ownership follows a deliberate seam freeze.
Keep canonical status/evidence/interruption handoff here, mutable assignments in the
execution system. Source/owned fixtures only; no production access, deployment,
push/publication, live schedules, mount/security changes or existing-archive init.
Preserve DBJ003 first-six migration checksums, global archive mutation exclusion,
consumer guarantees and all fourteen read-only MCP tools. No task5+ context loaded.

Initial constraints: immutable accepted Library versions/policy and full managed-ID
warnings must drive execution, never current TOML or dummy entries. Dependencies
remain warning metadata. Persist one resolved SHA before transfer and use it for
retry. Lease expiry is suspicion only: no second owner without exact stopped-owner
proof/reconciliation. Keep public REST/MCP/Hub and internal worker credentials
separate. Claims/messages/SQL are bounded and short; workers never open SQL.
Required functional fixture includes real Sync and Verify, so assess the missing
closed Verify admission adapter as part of this package rather than claim generic
execution from the initial Sync/Plan-only surface. Read supporting contracts and
ADRs progressively, change contracts before implementing, then assign isolated
schema/protocol/engine/test ownership.

## Completion evidence

Accepted2026-11-12UTC in this local commit after the final strict gate and unchanged
input verification. Detailed commands, failures, dispositions, hashes, owned
functional evidence and limitations follow. DBJ005 is next; stage2 remains active.
No deployment authority/profile, recovery retry, cutover, schedule activation or
stage acceptance is claimed by this component package.


### Inventory findings, contract refinement and isolated ownership

Read architecture C2/C6/C7/C10, INV025 and AD19, ADR index/168/115 and actual
runner/private verifier/services/SQLite source. Independent inventories find no
reusable resumable callable queue: retain legacy runner unchanged. Reuse bounded
length framing, duplicate-key rejection, protected socket parent/inode and Linux
peer identity, but create separate job DTOs and roles; never widen verifier to Hub.
Preserve ADR115/148/164 and INV014/015/023 legacy safeguards. Current native worker
profiles lack an explicit SQL mask: source import isolation alone is insufficient
for selectable deployment; source/bootstrap path/mount/FD separation must be proved.

Sync uses execution configuration, managed dependency warnings and catalog labels
for distinct purposes. _plan_repository resolves before retained handling that can
already rewrite current.json; durable acknowledgement must precede that path as
well as serial/queue-ahead download. Continue-on-error cannot swallow control loss.
RunReport sorts identities while item ordinals use configuration order; match by
identity, not zip. Two direct publication/retention fingerprint producers bypass
service envelopes and must agree. No dummy repository configurations or whole-
Library label loss. Config fingerprint remains operational normalized frozen config;
job intent digest separately includes versions/managed IDs/request identity.

Contracts updated BEFORE implementation: jobs claimed-execution section,
ADR168 worker/provenance amendment and INV025 refinement. Writer role only Sync/Plan;
new revision-only Verify scope in separate credential-free verifier role. Full/new
verification scopes and other closed commands refuse until deliberate adapters.
Claims initially paused, one active workflow including uncertain attempts; durable
sequence/digest ACKs and separate HMAC attempt capability, raw proof never SQL.
Complete current-Library label snapshots <=10k/8MiB; oversized snapshot refuses
claim and leaves queued intent, never a partial catalog rewrite. Leases/sockets do
not prove stopped owners. Independent companion leases and common flock stay.

Isolated source ownership from b92908e:
- Engine owner .scratch/dbj-004-engine: sync.py/services/commands.py/publication.py/
  catalog_capture.py, new job_execution.py and new focused tests. Shared approved
  LibraryMetadataEntry/Snapshot, ExecutionHooks, ExecutionCheckpoint, materialize,
  execution_fingerprint and fatal ExecutionControlLost. Explicit context propagation
  to joined producers and all safety callbacks. Transaction callback added; root
  owns one bridge in transactions.open_transaction after durable initial journal.
- Schema owner .scratch/dbj-004-schema: new job_attempt_schema.py and native tests,
  root alone appends migration7. First-six migration tuples unchanged. Physical
  controller/worker incarnations separate from stable logical execution_id and
  monotonic claim epoch. Deferred claim seal, global active-slot guard, immutable
  inbox/ACKs, stopped-owner facts, checkpoints/transaction IDs/attempt results.
  First attempt only until deliberate stopped+artifact retry barrier; no expiry
  reassignment. Control currentphysical controller may change after restart while
  exact old attempt reconnect remains valid. Metadata snapshot retained for exact
  lost-claim observation; token digest only, HMAC derived protected key across restart.
- Protocol owner .scratch/dbj-004-protocol: new job_protocol.py/job_process.py/
  job_ipc.py and focused tests, no SQL. Fixed-role peers plus full attempt scope,
  bounded claim/started/heartbeat/resolved/checkpoint/transaction/outcome/drain,
  original peer pidfd/start-time/descendant evidence, reconnect one pending message.
- Root: public intent/event DTOs, pure job_bootstrap digest factor, Library metadata
  snapshot, transactional claim/message DAO, admission/REST/client/CLI bridges,
  process-worker orchestration/bootstrap/isolation, human contracts and integrated
  actual controller/worker/fixture publication verification tests. Parent/peer files
  copied to isolated worktrees for typing are excluded from deliveries.

Root adds separate FrozenVerificationIntent/JobVerificationSubmission and tagged
FrozenJobIntent, with empty execution entries/items and immutable revision selector;
not a weakened fake Sync intent. Native admitted first event already supports
empty entries; conditional DTO selected-count validation handles Verify0 only.
Pure job_bootstrap.bootstrap_digest preserves existing accepted binding bytes
while allowing workers to verify trusted bootstrap without importing SQL modules.
No authority is deployment-selectable; stages3–5 and task5+ remain unread/draft.


### Integrated source and owned validation checkpoint

Engine6-file delivery34fe1b5a35c26c86ece97986cb99e6c6c34455462a6cdc554928d39d9dc6de27
integrated after review; original job_execution SHAa8182c12fa0bbbef668ac6204fc62fd4860065defb19b7fb4880bedcc1227113.
18focused3.98s, legacydomain260176.76s, retainedREST/privateverifier/lock6313.40s,
types0/lint/format/diff pass. Source protects original desired revisions, persisted
pins, exact prepared/retained/publication proof, complete current labels and all
fingerprints; context propagates into joined producers and a shared lost-control
latch aborts continuation. Root transactions.open_transaction bridges the exact
fresh durable journal before later effects; every actual run/publish/retention ID
is acknowledged once. No SQL capability enters engine hooks. Parent integration
96tests13.19s passes. Root later corrects metadata's required explicit SchemaOne;
source constructors and private negative goldens change, no default-version bypass.

Protocol7-file deliveryd67ec7b077aa36798870bf9b1b7ca48aa8f1488f84bb5a9cf5fe217c2edaf1a0
integrated: four source modules including stdlib-only job_inheritance and three
focused test modules.68focused16.14s,114legacy socket/listener/bootstrap29.71s,
types0/lint/format/diff pass. Two actual review defects corrected: a lease now
REQUIRES attempt_state/last_sequence so a fresh worker starts ONLY claimed/0;
existing pending reports reconnect from immutable canonical bytes, never a mutable
Envelope.data model. Source Pydantic import itself retains /dev/urandom FD3, so
clean inheritance is checked BEFORE model/protocol imports in a minimal stdlib
module; no FD3 allowance or unknown-FD close weakens the boundary. Original peer
pidfd/start/group/session and actual companion shared-flock fdinfo are checked.
Socket loss is not process death; live descendants block stop proof. Complete
proc/PID/UID view and escaped-descendant/cgroup/path/mount isolation remain
selected-bootstrap qualifications, not source-only installed claims. Firstattempt
only and persistent uncertain slot prevent unsafe replacement pending reconciliation.

Worker4-file deliveryf442732997f384a45f3a210bb14967ed7c11b3c282918c2e52bcd7d43f484534
integrated: job_worker/job_worker_bootstrap plus2focusedtests.27pass39.73s and final
control-loss1pass2.86s; types0/format/lint pass. Evidence
.scratch/dbj-004-engine/.scratch/job-worker/validation.json
SHA2562c97b8050c7b80554aded94c4bdaf8c1b093d62a486258a3ece9674f594c2bf0.
Real processes/peers, pinned Sync, original clean/integrity-failed offline Verify,
heartbeat/producer joins, exact started/resolved/checkpoint/transaction/outcome
ACK replay, drain and fresh-running-lease refusal pass. Inherited actual SQLite FD
refuses before config/token read. Python audit denial is source confinement, not
proof of installed native/cgroup isolation. Initial fixture SQLite ResourceWarning
corrected by explicit test-owned close; final ACK recovery no longer misreports an
actually acknowledged terminal outcome as still uncertain. Main combined worker/
protocol/engine/verification137tests56.68s passes before the explicit metadata-
version refinement. No runtime entrypoint or deployment is enabled.

### Corrected migration7 and controller

Initial native91pass10.44s used numeric fixture job IDs and failed to reveal implicit
REFERENCES jobs binding UUID jobs to INTEGER job_number. Actual controller/JobState
claim attempt1 exposed22fail/1pass and immediate FK rollback. BOTH attempt and
checkpoint FKs now explicitly reference jobs(job_id). New nonnumeric complete
claim/resolution/retained/outcome graph and native foreign_key_check pass. Prior six
migration checksums never change. Other preserved controller attempts:4fail19pass
fixture assumptions;1fail115pass metadata fixture; formatting-script collection
error; subsequent positive runs; regex/expected-digest fixture corrections. Exact
14attempt commands/hashes/logs are in final-manifest below, not discarded.

Corrected2-file schema initiallyea089105f812ea057e2894cccdfe2b7502bc2cd33cfaa3c3b4461e5c4d20ba44
was integrated; its draft is preserved in .scratch/dbj-004/schema7-before-wrapper.py.
Final sourcef7f343fa0ae675d8443dfd45a5a20ba7e3efe2785866e8409cb2d0fd1645e3ae;
native test5e283ef1338bd537daacdee5ba330db39bcf2a9c79d81cd5faeff617365caf5f;
final schema patch8859a81b9953371d7a3d83d402d709fa9b4629314fce01d08c50ccfced6b6a7d;
migration7checksum8fde825fcc0e0492b54356b0ed5c900d23a9178c546e83927c8594e2c44cb98e.
Canonical result cap remains4MiB; inbox allows exactly64extra bytes for its fixed
kind/envelope wrapper. Exact4MiB Envelope persists byte-identically; abovebound
refuses. Other bound/role/state guards remain. The root alone appends migration7.

Controller2-file patchec034105aa73151721a36c74305867572b071c79f5895d80779c95b6245fc47d
integrated after review; sourcee14f6c3b3c213b6805b2a0ba373dc82d15f6d012643d6dc4e382f64bc56cadd1,
test6aadb4cb41211b82865d6759b9043e7ca1ff4c597e5026cdcbf71c50f6a9a03e.
Latest controller/native136pass19.10s,types0/format/lint/diff pass. Manifest
.scratch/dbj-004-schema/.scratch/controller-checks/final-manifest.json SHA256
c0e3d6747ca667664730bbd7a591b545e38fc732ecd3166e5b2ba51a3d334e1f.
Stop proof is recorded while attempt stays uncertain/global slot occupied until
artifact reconciliation; process disappearance alone never lets a different queued
job claim. Every report, suspicion and stop-proof write has prospective bytecap
and immutable marker guards; matching duplicate ACKs remain observable at capacity.
Raw UTF8 worker key and derived capability are registered for redaction, with only
digests persisted and intentional private transport capability excluded from public/
persisted scans. Whole Claimed frame is validated before claim commit. Fresh grants
and protected authority are checked without rereading mutable product intent.

Root _USAGE now covers actual all-state event bytes, all registry/control/attempt/
metadata/inbox/ACK/checkpoint/observed-result/stop/transaction costs plus bounded row
allowances. New admission reserves its actual first-event cost too; no uncounted
pending event history escapes the shared max_bytes budget. Pure job_outcome.py
retains canonical ORIGINAL Envelope, matches identity rather than report order,
preserves known SHA when a failed report lacks one, and holds contradictory/critical
publication outcomes. Full original errors/warnings remain in attempt_results;
final item checkpoints use distinct bounded versioned classification/digest facts,
not truncated RepositoryRunResult DTOs.128KiB error case passes real SQL.
Root outcome20tests1.03s then20tests1.44s pass. Root initial collection guessed a
nonexistent OTHER_ARCHIVE_ID constant; fixed to explicit owned fixture UUID. Initial
Ruff4source/9fixture findings and4type findings were corrected without broad waiver;
new generic dictionary keys/time values now have the correct explicit types.

### Real controller/API/worker process evidence

Two-file test/fixture deliveryd75dea659dd7be1ad63c5746cd9896a47db26f05449a4b608b647121263ddeed
integrated; testecf0b26ec84475eb36edf86f40b4703e1180caa1a150713fe4f66dcdfc422499,
narrow worker-only helper165f2b35de03a95af8596fa808457f6f31b21adfa87d557c8c053f40650e10f6.
Latest3pass26.00s against final controller/schema/current outcome/accounting;
initial3pass28.66s and strengthened3pass26.74s retained. Full evidence
.scratch/dbj-004-engine/.scratch/job-process/validation.json SHA256
c7aa102ad52a8819b4a8d7992fc7eba920298c4a890a63427bbda0366c2b606b.
One actual controller child owns SQLite/Library/jobs/controller/two role sockets/
real HTTP; independent original worker processes have no DB imports/paths/FDs or
REST/MCP credentials. At root and /management, exact controller SIGKILL/wait then
inode/owner-checked reclaim of ONLY owned stale fixture sockets and same-DB reopen
preserve live worker, binding, attempt, epoch, domain ID, fingerprint and persisted
SHA despite Admin Save/head drift. Actual post-native-COMMIT resolved ACK loss has
one durable message and exact retry. Real ordinary-file publication and offline
verification with original result/journal identity pass. After actual publication,
worker SIGKILL and kernel stop proof still retain uncertain/busy state with no
result/replay. Exact resources are joined/closed. Production automatic listener
activation/reclamation and installed confinement remain later bootstrap work.

### Public wire and current primary checks

25-file wire/golden patch608f7857167e7cf1487fbdcdee3b0539cb90cdfd3432d3c8068a5f7ca14b5825
integrated; evidence218eb26e51e5e7b74fff49f58c061e474867d7aff0a6330fb3e056fc386aa444.
251definitions/93route modes,818hand-authored originals/2000negative refusals;
explicit command discriminator and three audited semantic ports, no generic hook
skip or fourth enum.341Python31.07s,54security,3085TS+14focused pass. Built real
React8root+8prefix tests validate824originals each, no skipped/retried cases;
all browsers/listeners/lifespans drain. Seven goldens include two private stored
ACK/metadata formats explicitly excluded from browser authorities. The latter
revealed missing-version acceptance; root makes metadata SchemaOne required and
missing/True/1.0/2 negatives pass. Generic archive decoder remains unchanged.

Root foundation first679pass/1fail42.85s: ONLY historical test expected runtime
schema6 while actual7; corrected to actual declared migration count. Historical
migration6 FSM tests pin their complete accepted edge table, while migration7 adds
proven queued failure and retained reconciliation edges. Next381pass32.52s.
Whole root format/lint pass; focused types0 after4explicit identity/time fixes;
whole types and primary controller/process cohort subsequently completed below. No package gate
or acceptance claimed yet. Required remaining work: inspect integrated failures,
finish human architecture/security/server/deployment/job troubleshooting and
seven golden links/dispositions, predecessor binary format7 refusal, owned broader
REST/CLI/MCP and source-worker functional checks, final applicable frozen strict
gate, final diff and local commit. Current selector stays DBJ004; no task5+ read.

### Primary verification, predecessor refusal and human documentation

Primary integrated controller/native/process/outcome/state cohort:
`rtk uv run --locked --extra server --extra mcp pytest tests/unit/test_job_controller.py tests/unit/test_job_attempt_schema.py tests/unit/test_database_job_process.py tests/unit/test_job_outcome.py tests/unit/test_job_state.py -q`
passed213tests57.01s; log
`.scratch/dbj-004/controller-process-primary-attempt-1.log`.
Whole types attempt1 found two test assertions that had not narrowed the new
public event union. Explicit AdmissionEventData narrowing fixes those assertions;
attempt2 passed0errors,30existing suppressions/77warnings. Warning inspection
(`--min-severity warn`, which exits1 when warnings are reported) identified two
new annotation warnings. The execution context manager now declares Generator,
and the depth-refusal fixture builds independently decoded nested JSON. No
warning or error suppression was added. Attempt3 had0errors/76warnings before
the second refinement. Final type/gate results follow; all logs remain retained.
Root annotation cohort passed43tests5.64s. Whole lint attempt2 passed. Format
attempt2 found one Python example requiring Ruff layout; formatting only that
example fixed it, and format attempt3 passed.

Actual retained b92908e schema6 wheel SHA256
e4a4a2abe569edf057d074b3d8cb001d9cd388c7a2128085ac40431bc3ace3d6 was
loaded under isolated Python -I and refused the actual current schema7 fixture
with HFAPI023/domain20. Prepare/refusal/current-reopen processes all exited0.
All58tables, complete sqlite_schema and identity PRAGMAs were unchanged before,
after and on current-owner reopen: logical SHA256
c5b54e5401d92cd5e5b31a504e26049d202f8e1ffb6722f56e6111bf86274f38.
The same queued job and controller/logical execution identity remained paused,
epoch0, with no claim. Archive path was never created. Python3.14.6/SQLite3.53.1,
2026-11-11T23:09:28.070021Z. Command:
`rtk proxy .venv/bin/python -I .scratch/dbj-004/predecessor-format-drill.py`.
Summary `.scratch/dbj-004/predecessor-format-drill-summary.json`
SHA2561dbc24b8e0864e50344c662304f331f211638132ebbecfd313e916ebcf353c29;
evidence `.scratch/dbj-004/format-compatibility-20261111T230926Z-c04bb739/evidence.json`
SHA25680da342a021374dda68d5a679c4c18b5ffb4dce68e0962fa91c3d1e88a34308d;
helper SHA25620b1fa5923905d621a0746a689bd65ea154d839a943dfe8bab7626526b74f2c2.
All15artifact hashes verified. No failed runtime drill attempts; a read-only rg
glob exit2 is recorded in the summary. This is owned source-format refusal,
not published-release/installed downgrade, authority cutover or restore acceptance.

Human page dispositions, all UPDATE, no consolidation/retirement: architecture
adds typed SQL-worker topology and AD12 product-authority amendment; jobs adds
claimed roles, provenance, retained/preflight transitions and user/operator
troubleshooting; server separates API/executor health, paused restart/drain and
shared byte limits; security states exact peer/HMAC/FD/process and installed
network/confinement limits; deployment describes source-only qualification without
inventing selectable services; schemas links all seven actual new goldens and
separates4MiB original results from64-byte fixed wrappers/classification facts;
API/CLI/client document strict offline revision Verify and typed event families;
development provides actual focused source-process commands. INV025 and ADR168
are amended with the same scope and deployment limitations. Existing recovery,
legacy protected-helper, stage1 read, schedule and consumer guidance is RETAINED:
source components do not replace their authority or safety requirements.

Independent read-only documentation review found the pre-lease claim-retry
sentence needed its pending worker change, and corrected an overstated source
verifier-network-denial claim to actual offline initialization plus installed
network qualification. All paths/examples/protocol bounds otherwise matched
source. `rtk proxy uv run --locked --extra server --extra mcp python scripts/check-docs.py`
passed221human documents/32helpers in attempt1. Final post-integration docs/gate
validation remains required. No task5+ context loaded; no production/deployment,
publication, schedule enablement, archive initialization or security/mount change.

### Bounded lost-claim response refinement

Four-file delta `.scratch/dbj-004-engine/.scratch/job-claim/claim-delivery.patch`
SHA2562dc9f4bcf30feab7b345d8ce419bba02326370235f8a427ad7104807664f8a30
integrated after strict applicability and source review. Before any lease or
pending report, the original worker retries hello/claim only within its finite
configured attempt/timeout budget and against the same protected binding.
Changed bindings drain/refuse. The existing claimed/sequence0 dispatch guard
continues to reject already-started work. No public POST retry was added.

New real-process cases lose an actual committed claim grant at root and
/management, retain identical worker/attempt/epoch/domain identity and exactly
one Started/publication/result. A native SQLite owner os._exit(73) before COMMIT
observes the complete uncommitted seal/attempt/event, then fresh reopen proves
zero claim/attempt/event/message/epoch changes and the original queued job; the
same original worker eventually executes it once. This does not prove a stopped
owner or permit replacement. Initial targeted3tests16.61s and fullprocess6tests
41.37s pass; finalworker19tests50.13s pass (earlier19tests38.11s retained).
Final focused lint/types0/format4/whitespace pass. Exact commands, source hashes,
failed exploratory fixture/type/format attempts and first lint diagnostics are
retained in `.scratch/dbj-004-engine/.scratch/job-claim/validation.json`
SHA256ae9c3c29e519afe7dedfc02aefae90bb8cf3f5e4da6863614b426ef636beccfc.
The exploratory invalid-lease fixture expectations were wrong because the DTO
refused before its fake grant cache; that exploratory change was removed without
relaxing source validation. Main integrated worker/process rerun remains pending.

Whole primary types attempt4 passes0errors with the original30suppressions and
75warnings, restoring the accepted warning baseline. The independent JSON depth
fixture passes25tests1.33s. Human docs alignment attempt2 passes221pages/32helpers.
The schemas introduction's obsolete blanket no-database sentence is corrected
to the established local-SQL/outside-NFS boundary; durable archive JSON remains
unchanged. No legacy recovery or agent history was removed.

Interruption/next-package constraints: startup currently always pauses; later
recovery/bootstrap must distinguish protected operator pause from restart and
resume only after proof. Firstattemptonly and known-stop-still-uncertain hold are
intentional until artifact reconciliation. Preserve the exact canonical bytes of
accepted intent when extending models: reparsing and reserializing added default
fields would invalidate existing digests. Review verbose retention's100-event
read bound when adding longer live progress; never delete unexplained history.
Source group/session observations cannot certify escaped-descendant or installed
mount/network isolation. No later-task contract or implementation is loaded yet.

### Frozen strict gate in progress

The main integrated final worker/process command
`rtk proxy uv run --locked --extra server --extra mcp pytest tests/unit/test_job_worker.py tests/unit/test_database_job_process.py -q`
passes25tests101.21s. The main retained transport cohort command
`rtk proxy uv run --locked --extra server --extra mcp pytest tests/unit/test_durable_jobs_api.py tests/unit/test_durable_jobs_cli_functional.py tests/unit/test_cli_jobs.py tests/unit/test_client_jobs.py tests/unit/test_job_wire.py tests/unit/test_rest_security_gate.py tests/unit/test_mcp_security_evidence.py tests/unit/test_mcp_tools.py tests/unit/test_indexed_mcp.py -q`
passes348tests218.40s. Logs are
`.scratch/dbj-004/claim-process-primary-attempt-1.log` and
`.scratch/dbj-004/transport-primary-attempt-1.log`.

A bounded three-file additional Verify client/CLI delivery is integrated:
initialpatch e2109e0f027a71f2c79763925c29ff6251fc869b17bb985f5e630ceb4fc38891,
correction07f1a69976402df10d8f958a8f15a7b70303880d3fc059491c2e1c197ae18622,
finalfullpatch961a8118aea8b6d45ff0fa5bdc8749d8da1d858cb479c15dc6bf3fe0064c72dc,
under `.scratch/dbj-004-client-tests/.scratch/verify-client/`.
It exercises frozen single-POST Verify bytes/uncertainty, immutable selector refusal
before client creation, zero-item typed detail and real root/prefix CLI loss,
reconnect and policy drift. Read-only review corrected fixture injection ordering:
the existing fake deliberately loses the first matching response per controller,
so deliberate same-key POST observation now precedes restart. Restart checks use
fresh CLI GET/detail/lookup/history; no response retry or source relaxation was
added. Earlier loaded fixture attempts are retained; final results pending.

Post-integration whole format4/lint3/types5 and docs3 pass; types remain0errors,
30original suppressions/75baselinewarnings; docs221/32. One read-only combined
tail used a nonexistent guessed agent log filename and exited1; actual test log
is tests-attempt-1.log. This was an evidence inspection error, not a test result.

Source freeze `.scratch/dbj-004/gate-inputs-attempt-1.json` covers1,055tracked or
untracked nonignored inputs, excluding only editable docs/agents records.
Manifest SHA256ad6ad6809926d015deb5bb0d37b76d532c1c244b5be0daf0a3dd9a849d004d3e.
Strict command (source/owned fixtures only):
`rtk proxy env HFCACHE_WEB_INDEXED_CADDY=/home/tyler/Projects/hfcache/.scratch/web-005-offline-inputs-6q_nipjw/caddy HFCACHE_WEB_INDEXED_CERTUTIL=/home/tyler/Projects/hfcache/.scratch/dbr-008/functional-nss-tools-1/usr/bin/certutil HFCACHE_WEB_INDEXED_RUNTIME_PARENT=/home/tyler/Projects/hfcache/.scratch/dbj-004 PLAYWRIGHT_BROWSERS_PATH=/home/tyler/Projects/hfcache/web/.cache/ms-playwright scripts/check.sh --require-web --with-build`.
Log `.scratch/dbj-004/package-gate-attempt-1.log`, started2026-11-11T23:19UTC,
live owned session39023. Do not accept or commit before actual final exit0,
required owned checks and unchanged-input verification. Root-only writer; no
task5+ context loaded. Active goal continues through all remaining packages.

Additional Verify tests final results: typedclient/CLI169pass4.97s; corrected
actual TCP/SQLite fresh-process CLI root/prefix2pass49.80s; final Ruff/format/
types0/diff pass. Initial earlier-loaded cohort171pass2fail176.71s is retained:
both deliberate lost-response injections reoccurred after fixture restart and
were incorrect test ordering, corrected as above without source changes.
Exact commands, baseline/final file hashes and all logs are in
`.scratch/dbj-004-client-tests/.scratch/verify-client/validation.json`
SHA2565558d8bceed0382bf5b0dd64d3d6ddac1a7e00f203a3d9470f0bcc0947a6242c.
All owned processes/listeners/SQLite lifespans drained. Gate is still running;
no acceptance or commit inferred from focused results.

### Interrupted gate1 and outcome-consistency correction

Independent read-only review reproduced a real classification defect: a typed
revision-verification report could carry failed findings but report/Envelope
exit0 and become succeeded. Gate1 was deliberately interrupted by SIGINT to
its exact owned pytest PID2265561. Fixture cleanup completed and session39023
exited2 after465passed/52deselected134.89s; no test failure was observed before
the interruption. Gate1 log SHA256
4057f59dd0116be202d21c4a7de54e58bc45f252df95047c66ef288ad178fa4f.
This interrupted gate is not acceptance. Its frozen manifest remains preserved.

Contracts already require truthful original outcomes; jobs now explicitly states
verification findings/outcome/exit consistency and success-with-errors refusal.
The new worker classifier checks findings→integrity40, nofindings→success0,
zero-exit Envelope/report errors, and error-bearing successful repository rows.
Existing durable-report decoders and archive formats remain unchanged, preserving
legacy parsing. Warnings alone retain documented success. Contradictory results
remain original attempt evidence plus attention, without a fabricated terminal
job result. Safe successful siblings can still retain their independent facts.

Three new pure negative cases fail before the fix (3failed20deselected0.96s).
First post-fix cohort65pass4fail11.05s had correct classified states but incorrect
fixture comparisons: typed EnvelopeProblem materializes context/repository
defaults. Expected preservation now compares original typed Envelope JSON,
without altering source serialization. First focused lint found two PT006
parameter-name forms; corrected to tuples. Subsequent75tests53.28s passes.
Six additional isolated success-with-errors cases first validate their clean
baseline, then inject only the contradiction at Envelope/report/row level.
The native SQL/real-peer Verify matrix covers clean0 success, findings40 failure,
findings0/clean40/clean0+errors attention; original attempt JSON persists and no
job_results row exists for attention. Final classifier/controller76tests14.04s
passes. The expanded classifier/controller/actualprocess/worker cohort started
before the final fixture-only refinement remains running; final result below.
Logs: verification-contradiction-red-attempt-1, -green-attempt-1/-2,
outcome-matrix-green-attempt-1/-2, contradiction-lint/types and whole format6/
lint5/types7 under `.scratch/dbj-004/`. Whole format/lint pass; types0errors,
30original suppressions/75baselinewarnings. Native schema7/checksums did not change.

Final independent read-only in-memory probes confirm validclean0→success,
failedfindings+exit0 and clean0+errors→evidence_unsafe with original typed JSON
preserved, process0. Bounded handoff review finds exact-peer/HMAC/sequence checks
before duplicate observation, atomic terminal ACK/result/item/event writes,
claimed0 dispatch guard and producer joins consistent. No further concrete
terminal/replay/control-loss issue found in that reviewed boundary; installed
qualification is still unproved and not claimed.

Strict gate2 started2026-11-11T23:27:02UTC in owned session72676, same exact env/
command as gate1, log `.scratch/dbj-004/package-gate-attempt-2.log`. New frozen
1,055-input manifest `.scratch/dbj-004/gate-inputs-attempt-2.json` SHA256
f8c11e5fae54af44282f184cb5aab067de9470852f8d75fcc6403ae1cab92bde.
Verify it with `.scratch/dbj-004/verify-inputs.py 2` without overwriting gate1.
No source/human-doc edits while gate2 runs; task evidence stays editable.
DBJ004 remains in_progress; no task5+ context loaded or commit/acceptance yet.

### Gate2 diagnostic-only failure and gate3 restart

The expanded outcome/controller/realprocess/worker cohort passed100tests91.61s
(`outcome-matrix-green-attempt-1.log`); final fixture-refined classifier/controller
passed76tests14.04s (`outcome-matrix-green-attempt-2.log`). Documentation attempt4
passed221human documents/32helpers. These focused results did not accept gate2.

Gate2 exited1 after12378passed/1failed/52deselected1781.66s. Sole failure:
`tests/unit/test_config_wire.py::test_discriminated_union_lowering_refuses_any_new_or_callable_discriminator`
expected the obsolete diagnostic substring "fixed managed-edit" while the actual
still-refusing exporter reports "Only closed managed-edit or frozen-job
discriminators are audited". All invalid discriminator cases still raised the
expected ValueError. This was an assertion on changed diagnostic wording, not
acceptance of an unknown discriminator or a runtime union defect. Root's initial
brief classification was refined by the exact failure traceback. The test is
renamed to unaudited-or-callable and its expected diagnostic now matches the
closed, audited managed-edit/frozen-job families; no refusal check was removed
and no runtime code, export grammar, invariant or archive format changed.

Gate2 log `.scratch/dbj-004/package-gate-attempt-2.log` SHA256
29077e7cd796549ef6602d48bd2e1dae5773355cc67af2274da997ec6270bd0d.
All1,055inputs rehashed unchanged against manifest f8c11e5f…92bde before the
diagnostic fixture correction; evidence `gate-inputs-final-attempt-2.log`.
Because check.sh stops after failed backend tests, gate2 did NOT run build,
wheel profiles or its web phases. No package acceptance is claimed.

Exact focused correction command:
`rtk proxy uv run --locked --extra server --extra mcp pytest tests/unit/test_config_wire.py tests/unit/test_job_wire.py tests/unit/test_wire_contracts.py tests/unit/test_web_wire_contracts.py tests/unit/test_web_wire_corpus.py -q`
passed103tests25.75s; log `wire-diagnostic-correction-attempt-1.log`.
Whole format7/lint6 pass. Gate3 started2026-11-11T23:59:27UTC, owned session76360,
log `.scratch/dbj-004/package-gate-attempt-3.log`, same strict command/env as
gate2 with explicit `PYTEST_ADDOPTS=-x`. This stops on the first test failure;
it excludes no additional tests and a successful run must execute the complete
selected suite. Frozen manifest `.scratch/dbj-004/gate-inputs-attempt-3.json`
has1,055inputs, SHA256
274ee941d07b401749911bbfa7de09aa682e9434e06fa0543962453d1a7aae17.
Verify with `.scratch/dbj-004/verify-inputs.py 3` and preserve prior attempts.

A separate isolated, current-source full web preflight is delegated to catch
unperformed whole-browser integration before another backend run finishes.
It may not edit primary source or replace the required final whole-script exit0.
No later task context is eligible or loaded; DBJ004 is still in_progress.

### Complete isolated strict-web preflight

The independent preflight completed all14ordered contract-export/WEB/API steps,
first attempt, exit0, with zero tracked edits. It used its own UV environment,
pnpm store and node_modules, and the existing provisioned browser binaries.
Frozen install6.8s; export4.129s; check:wire4.047s; lint73.172s; types37.045s;
strict negative fixtures7.7s; authsandbox23cases; functionalmetadata19cases;
unit4316passed24.991s; combined component+unit4687passed101.129s, no skips.
Coverage: lines94.23%, branches89%, statements92.68%, functions93.97%.
Production build4.353s; builtChromium16passed56.6s (wrapper60.621s), no skips/
retries; actual200%browserzoom/320CSS keyboard/scroll/pagination6.804s.
RealHTTP/APIReact8root+8prefix cases pass35.872s. Production-built indexed UI
through owned Caddy/Basic/SQLite at both prefixes passes69.074s. All required
source/API/Caddy lifespans/listeners and exact browsers drained; indexed short
runtime removed and archive bytes preserved.

Evidence `.scratch/dbj-004-web-preflight/.scratch/web-preflight/validation.json`
SHA256114426b3604caefef64438f8085b4aef3e2929c915fe1987ae4f9866ed44447e
retains exact commands, per-step logs/timings,45artifact hashes and cleanup.
Snapshot manifest274ee941… matches all1,055inputs/pathsets in current primary
at2026-11-12T00:10:53UTC. One harmless early tail of stage logs not yet created
exited1 and is recorded; no preflight product/check failure occurred. Source
preflight does not establish installed, stage or whole-gate acceptance.

The bounded additional documentation check found no managed-edit-only union
claim in development's generated-contract section or the typed client guide.
Their three-pinned-enum claim remains correct and does not restrict explicit
audited union families. No human-doc correction was needed. Main strict gate3
remains active and must still complete all backend/build/WEB/smoke phases.

### Accepted strict gate3 and local delivery

Gate3 completed exit0, observed2026-11-12T00:39:17UTC. Its exact environment and
command are recorded above, including PYTEST_ADDOPTS=-x (no added exclusions).
Backend12379passed/52opt-in excluded1915.73s; format1119files/lint/types0errors
(30existing suppressions/75baselinewarnings),221human documents/32helpers and
contract-export drift passed. Build produced the actual sdist/wheel and locked
base, server and server-plus-MCP installations/import/help/version all passed.
Strict web:4316unit17.59s;4687combined component/unit80.37s; coverage statements
92.68%, branches89%, functions93.97%, lines94.23%; no skips. Production build,
16Chromium46.2s, actual200%zoom/320CSS keyboard/scroll/paging and exact owned
browser/listener cleanup passed. ActualHTTP/APIReact root/prefix and indexed
production-built UI through owned Caddy/Basic/SQLite root/prefix passed. Final
wheel/catalog/actualCLI socket smoke16passed/12415non-build excluded55.53s.
Final script printed all checks passed and exited0. No installed/deployed/live
archive acceptance is inferred from these source/owned fixtures.

Gate log `.scratch/dbj-004/package-gate-attempt-3.log` SHA256
7c524f674d34393b62e1fb8909ebe309690b53176e0af1fa7f55e1ee50762656.
Final `.scratch/dbj-004/verify-inputs.py 3` exits0 and confirms all1,055input
names/content unchanged against274ee941d07b401749911bbfa7de09aa682e9434e06fa0543962453d1a7aae17;
output `.scratch/dbj-004/gate-inputs-final-attempt-3.log`. Final whitespace/diff
review passes. All modifications are owned package4 source/tests/contracts or
authorized task records; no runtime dependencies, accepted prior migrations,
consumer publication format or fourteen-tool MCP surface changed.

Actual gate fixtures:
`.scratch/web-read-fixture-dhi4m22v/SUMMARY.json` SHA256
4d00130db3e28a5358c87608c9ba81442bf9a6418e417ca46fa1253d229bcf4b
has both API lifespans/listeners drained;
`.scratch/web-read-fixture-8hhxickc/result.json` SHA256
d0f46583b82737fa1307e06cfeae56a61226f1275a2713197f9653456604a082
has both prefixes passed, source_drained/api_drained/caddy_closed/archive_bytes_preserved
true and the short runtime removed. The earlier complete isolated web preflight
and its45artifact hashes remain independent retained evidence, not a substitute
for the now-completed whole gate.

Retained the actually built/tested schema7 wheel for the next compatibility drill:
`.scratch/dbj-004/schema7-wheel-from-gate3/hfcache-0.3.4-py3-none-any.whl`
SHA256e58dcdc7a591d52fc093de93359f5d9f573f9e05fc9750ea9ffd2ecf16c8b39e.
All169wheel Python modules match current source bytes. Provenance
`.scratch/dbj-004/schema7-wheel-from-gate3/provenance.json` SHA256
75f6518a1c32cf6c8e70a523ffbb8aafe9936b2cc94dddf422a6533cbaa635f0
binds reviewed b92908e base, final input/gate hashes and every module. Helper
`.scratch/dbj-004/retain-wheel.py` and output `retained-schema7-wheel.log` are
retained. The schema6 predecessor/proof and every prior failed/interrupted gate,
agent delivery, fixture mistake and inspection failure remain preserved.

Local delivery only. Stage2 still requires later progress/recovery/scheduling,
all remaining closed command adapters, migration/backup/fenced restore/cutover,
browser workflows and adversarial/integrated acceptance. Deployment/publication,
production data, live schedule transition, existing-archive initialization and
host/NAS/mount/security changes remain separately authorized operator actions.
Installed PID/UID/proc/descendant and path/mount/network/credential qualification
remains a source-bootstrap/cutover requirement, not a claimed deployed proof.
Keep migrated schedules disabled. Preserve firstattemptonly/uncertain hold until
safe reconciliation is implemented, old canonical intent bytes during schema
extension, and longer-than100-event retention review in the next eligible work.
Stages3–5 remain draft; the active goal continues after this coherent local commit.
