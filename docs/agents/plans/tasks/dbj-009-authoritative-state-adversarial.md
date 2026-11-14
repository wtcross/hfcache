# DBJ-009: Prove durable-state failure and compatibility behavior

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-008](dbj-008-simple-job-and-config-ui.md) |
| Owner | Codex, authorized stage-2 execution |

## Outcome

Validate the new owner under crashes, duplicate delivery, damaged state and browser-independent observation.

## Required context

All preceding DBJ tasks; testing-and-acceptance and recovery references; legacy adversarial operation tests; current strict wire/functional tooling.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Run a checkpoint-complete fault suite covering atomic admission, lost responses, worker claims, publication/SQL gaps, helper outcomes and cancellation races.
2. Exercise duplicate/out-of-order worker reports, wrong epochs, policy edits after admission, same-ref/different-SHA jobs and old-key namespace requests.
3. Verify DB-full/lock/backpressure/corruption handling, bounded events/history, authentication changes, secret redaction and safe failure when authoritative state is missing.
4. Run migration, mixed-client, explicit downgrade refusal and skewed restore drills. Verify old schedulers cannot revive accepted work.
5. Recheck stage-1 read latency and zero-NFS read behavior under real progress/configuration write pressure; retain measured regressions and fix them.
6. Test normal workflows with no browser storage and an entirely new browser session rather than only state-store mocks.

## Acceptance criteria

- The new durable guarantees have actual process/transaction-boundary evidence, not just unit mocks.
- No fault path duplicates conflicting publication authority or loses an acknowledged accepted specification.
- Legacy compatibility is explicit and missing history remains unknown.
- Read responsiveness and human documentation remain valid under job progress load.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update tested failure symptoms and recovery guidance as results refine behavior. Keep raw traces in agent/test artifacts; human docs state supported guarantees and limitations, not a list of passed packages.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

The procedures below were planned requirements. Results now distinguish executed
focused checks, failed attempts and remaining integrated acceptance. Record real
file paths and exact commands alongside each actual result.
Use real SQLite/process/storage boundaries where the procedure requires them; mocks
do not prove those properties. Full details are in the
[testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Required procedure | Result | Evidence |
| --- | --- | --- | --- |
| Unit | Run exhaustive relevant state transitions and malicious/invalid worker/HTTP payload cases. | passed on frozen Source12 | Actual strict gate14: 13,731 passed, 52 expected opt-in deselections, zero failures/skips, 2,817.83s. Real fault, state, authentication, bounds, redaction, read-owner and malicious-payload cases ran. All earlier failed attempts remain below. |
| Integration | Run real multiprocess crash/restore/duplicate-delivery suites and indexed-read regression benchmarks. | passed; earlier failures retained | Current gate runs real native SQLite/process/publication/restore/FULL/busy/queue/WAL cases. Execution-identical Source10 full-scale pair: 16,000 baseline and 1,040,000 pressure reads, zero measured read/warmup/importer/native errors, all 16 floors/p95/outage ratios pass; reviews `33f10377`/`290b8691`. Native producer/counter/hash/frozen-intent/drain proofs hold. Actual accepted-008-wheel root/prefix compatibility drill: 20 processes joined/stopped, review `50f9b919`. Source11 changes two test-fixture imports and Source12 one internal fixture socket path; all execution bytes remain bound unchanged. Cold-profile failures remain documented. |
| Functional | Run the real API/Caddy browser/CLI acceptance journeys with reconnects, lost responses and disabled browser storage. | passed on current Source12 owned fixtures | All five required real API/UI fixture families pass, including Caddy/Basic/SQLite indexed reads, durable reconnects, retry/cancellation/restart and all six root/prefix normal/reopen/real-restore-held Database UI phases. Browser storage getters/methods denied throughout; same jobs followed across sessions, actual REST/CLI and exact fourteen authenticated MCP tools checked. All fixture families close normally; seven-scope current process scan empty, `70c09feb`. Expected CLI watch exit 30 preserves a failed original outcome. Final audit `064641eb`. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed applicable owned checks; retained external-link limits explicit | Human review13 `16c17be4`: 13 pages, 178 anchors, 1,014 local references, 30 syntax-only shell fences and one TOML example, zero findings. All human bytes remain unchanged through Source12; ADR169/170, INV024/025 and source contracts reviewed. Current gate documentation alignment: 225 human documents/35 helpers. Eleven official URLs retain prior content review; five older external URLs remain network-unverified. Syntax examples are not installed operator executions. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | actual strict script passed; disclosed tool amendment verified separately | Actual unchanged `scripts/check.sh --require-web --with-build` exits 0, all 28 phases: 13,731 backend, 4,624 web unit/5,010 combined web tests, 16 built-browser checks plus actual zoom, all five real API/UI fixtures, three locked wheel profiles and 16 build-smoke tests (13,767 expected deselections, 53.18s). Source12 `c7c5861a`/1,240 both roots and support bytes stay exact. Original outer wrapper exits 99 with `adapter_unchanged=false`, preserved unchanged: a predeclared, exact-reviewed build-only temporary-directory amendment is verified by separate checker2 `f260f0cc`, not relabelled as byte identity. Actual two pytest argv, phase-specific protected paths, exact counts/no skips and all other helper AST are proved. Original result `b1b3c299`, log `2d3aa209`, final independent audit `064641eb`. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated2026-11-12 after accepted DBJ008 local commit
`6c0d24c15700f90a51554bde5e0236d53968d73d`, clean main and no competing changes.
The same existing selector continues only stage2; DBJ001–008 are completed,
DBJ010 remains unread and stages3–5 draft. Actual schema remains twelve native
migrations, selected existing-only authority, frozen execution1 and guarded Sync2/
bootstrap2. DBJ008 strict gate4 passes13,286backend,4624unit/5010combined UI,
16built browser, all five real API fixtures including six normal database UI/
reopen/restore phases, three wheel profiles and16wheel smoke. Its1,223 committed
inputs exactly match the frozen gate; actual tested201-module wheel SHA
`4e4990bad73159c24dea264c59fbf21e184e84eb5450ca58a871e8163fd71a91`,
commit-binding proof SHA
`679af38313f7a0278267c0866948bd1d69f1631df36694dce001b5b1520af5b3`.
Failed attempts and provenance remain in DBJ008, not silently reset here.

Authorized scope is source and owned fixtures: checkpoint-complete adversarial
qualification and any concrete repairs, real SQLite/process crash/restore/duplicate
evidence, migration/downgrade/scheduler exclusion, missing/corrupt/full/locked state,
bounded/authenticated history, and stage1 read latency/zero-source-I/O under real
progress/configuration write pressure. Fresh storage-denied normal browser/REST/
CLI/MCP journeys must remain actual runtime evidence. Root is sole PRIMARY writer;
initial parallel lanes inventory existing coverage/gaps and proposed exact owned
fixtures before isolated implementation. Mutable planning and raw evidence remain
under `.scratch/dbj-009/`; this task owns canonical status and acceptance.

Review the bundle testing/recovery references, INV024/025 and relevant ADR167/168
and failure/recovery contracts before edits. Record precise coverage/checkpoints,
actual benchmark corpus/load/budgets/results, documentation dispositions and failed
attempts. Required source checks must actually run; installed/production qualification
remains separately authorized with DBJ007 prerequisites. No push/publication,
deployment, production data, live schedule activation, NAS/mount/security change or
existing-archive initialization is authorized. DBJ009 is not yet accepted.

Initial inventories are retained under `.scratch/dbj-009/`: jobs18-checkpoint/
40-input matrix SHA
`d7335c44bbf2a94dc71367f57be40bca131c0fcfef8a1228efe2811af2a756c2`,
compatibility50-input/seven-historical-proof matrix SHA
`243510183816a764afa306050171dc8ad7aa6695769de7f8260d83ec4962870d`,
read-pressure24-input inventory SHA
`af7889fc94604a86e7459a0fa6db79b391f052501a0e645f6230335a3aabefe4`.
These are inspection/proposed checks, not executed new acceptance.

The source has actual admission pre/post-COMMIT process death, claim/grant loss,
worker interruption, native seals/epochs, version/pin/privacy/retention tests and
migration/restore guards. Identified evidence gaps require real controller death
around resolved/checkpoint/outcome COMMIT, actual worker termination at all four
filesystem publication checkpoints, durable admission/report semantics under real
SQLite FULL/busy/WAL/queue pressure, and legacy CLI/scheduled observer plus installer/
startup processes across selected and genuine downgrade-hold states. Raised domain
CrashError fixtures remain valuable filesystem evidence, not process-death proof.

Three new detached private worktrees at6c preserve all DBJ008 histories. Root alone
edits PRIMARY. Exact source ownership is disjoint:

- `.scratch/dbj-009-faults`: `tests/unit/test_database_job_process.py`,
  `tests/fixtures/job_process_worker.py`, new `tests/unit/test_job_native_faults.py`.
  Cover eight pre/post resolved/prepared/committed/outcome SQL cuts, four actual
  post-filesystem checkpoint worker kills, and native durable FULL/busy/queue/WAL.
- `.scratch/dbj-009-compat`: new
  `tests/fixtures/authority_compatibility_process.py` and
  `tests/unit/test_authority_compatibility_process.py`. The ordinary gate must work
  without ignored historical artifacts; a separate required owned drill uses the
  actual accepted DBJ008 wheel read-only. No fake live API exists under downgrade
  hold; actual stopped-endpoint observation differs from selected HTTP503.
- `.scratch/dbj-009-reads`: `scripts/benchmark-indexed-reads.py`,
  `tests/unit/test_indexed_benchmark.py`, new `tests/indexed_authority_pressure.py`,
  `tests/fixtures/indexed_progress_worker.py` and
  `tests/unit/test_indexed_authority_pressure.py`. Add optional native20reports/s
  and LibraryCAS10saves/s stress, measured through actual native APIs and new SQL
  commits, not duplicate ACKs or raw SQL tick insertion. Preserve default behavior.

Each lane must use a real private locked server/MCP environment, preserve failed
attempts and freeze exact before/after file hashes/modes with its patch. No shared
source/dependency symlinks. Root owns human docs, contracts, matrix integration,
benchmark resource coordination, whole gates and acceptance. No product defect has
yet been demonstrated; runtime changes require evidence and contract review first.

INV024/025 and ADR167/168 were reviewed: single writer/current snapshots,
zero-source-I/O reads, unchanged budgets, immutable intent, measured progress,
stopped-owner/publication reconciliation and missing-state holds remain required.
Root corrects ADR167's stale unselectable-source sentence to the existing selected
workflow in ADR168 without granting installed authority. No new architectural
decision or runtime dependency is introduced by diagnostic stress/test fixtures.

The current benchmark is `scripts/benchmark-indexed-reads.py`; staging-import
pressure alone does not prove native job/configuration contention. Required new
acceptance uses fresh current-tree default and pressure corpora on the documented
four-CPU/eight-GiB budget,10,000repositories/three retained publications/~one million
manifest rows,20readers, at least1000baseline samples and6000pressure samples per
class/boundary/source phase. HTTP defaults remain unchanged; service20-reader
stress stays diagnostic. Keep p95 Library/facets≤200ms, detail/files≤100ms and
outage ratio≤1.25. Each pressure class needs≥10s measured overlap,≥150 new committed
progress rows and≥75 committed CAS Saves, with bounded2000/1000units and no retry
bursts. Source-denial, errors, writer latency, WAL, CPU/RSS and actual commit/version/
sequence counters remain part of assessment. No passing benchmark is claimed yet.
One real native job/attempt/producer lifetime per boundary avoids inventing recovery
or terminal outcomes to open later work. Fresh separate service/HTTP corpora retain
their actual reader limits; ending a partial producer preserves its uncertainty.

All three isolated packages are now imported after exact before/after hash and
mode review: five fault/compatibility files and five pressure benchmark/test files.
Root's retained integration runs pass31actual process/SQLite/compatibility tests
in213.31s (`root-fault-compat-attempt-1.log`, `.scratch/d9t1`) and40pressure/
benchmark tests in30.99s (`root-reads-attempt-1.log`, `.scratch/d9t2`). Full
Pyrefly reports0errors/30existing suppressions/78warnings; owned Ruff checks pass.
These focused checks do not establish the required full-scale latency or final
integrated gate. No runtime module, dependency, schema or wire format changed.

Pressure packet1 was withheld: its worker descriptor disclosed a database path
as denial metadata. Packet2 removes that path, restricts source-side open/read
capabilities and proves denial against a disguised real SQLite fixture. Its
manifest SHA is `89779b2d06d856ed090815c5a4cb1b894e547f5040970fbc53a617eb7ec9cee7`;
the imported tar SHA is
`7875cdf0ddbe894fcdc46e734749d20624bb1cfc3213c5eb223b26c1655e5c37`.
The source worker has no SQL path, module or connection capability. This is
source-fixture evidence, not installed OS sandbox qualification.

Actual resource probe verified user-owned4CPU quota/8GiB memory, UID1000,
affinity0–3 and Python3.14.6. Fresh full-scale baseline1 started2026-11-12
23:27:31UTC in `.scratch/dbj-009-benchmark-baseline-1` with10,000repositories,
34files/retained publication,20readers and1000samples/class/phase/boundary.
All1,229 non-agent inputs are frozen; source-set SHA
`dd9af365f53c1210da364dc0ace51311fbe5f43d7a1752ee11df837cb624098c`,
manifest SHA `4be5a7de4971b14e01c6c16dfbeb684baaf07b70c6d3e0d8ce2bc35509daae6b`.
No other heavy checks or source edits run concurrently. Baseline1 exited1: its
only failed measured check is HTTP source-blocked file listing p95=103.251361ms
against100ms (healthy89.024230ms). Other measured checks, full-scale shape,
zero measured errors and source-denial proofs pass. The failed result is retained
with SHA `059efcd6a83e9b61ab71dcc002dcd86c124e9f6fe6f672857ab9a90826b08d7d`.
Direct file-service p95 stayed61.406→61.291ms; measured requests hit the cache,
so inspection currently points above SQL, not to an archive fallback. CPU
throttling and memory-limit events were zero. No performance repair or new
acceptance is claimed. Fresh unchanged-source6000sample pressure1 now runs in
`.scratch/dbj-009-benchmark-pressure-1` under the same budget, while read-only
inspection investigates HTTP response/pool costs. Targets remain unchanged.

Pressure1 failed before any completed measured class: its native producer exited
HFAPI016 after225journal events/224new SQL progress commits and178CAS Saves.
Twenty direct service callers competed with native-report/CAS snapshots for a
twenty-slot diagnostic reader owner; the fixture also used one raw JobClient
exchange instead of the actual worker's bounded3attempts/.1s same-frame policy.
Those are fixture defects to repair explicitly, not grounds to change production
defaults or lower pressure minima. Continued CPU-bound reads could not qualify
after producer exit. Root stopped only the verified owned benchmark PID with
SIGTERM, observed exit143 and verified both owner/producer PIDs absent; no native
terminal, recovery or effect-free outcome was invented. The interrupted attempt
is not a completed benchmark. Owned SQL/WAL, journals, stderr, checkpoint result
SHA `61b786e3e8fcb306968bd641762de1c7dd2469cc53e8024d520e6abcfd6ec28e`
and stop record are retained. All1,229inputs remained exact bytes/modes/kinds
through both attempts; archive SHA
`15ebeb2645d84b07302cf20b2dd1136324811e6f8f5767b590997a6a0b4df61f`.
The source freeze now ends for evidence-driven fixture/performance repairs.

Read-only final fault matrix has18areas/168exact test references/47source pins,
SHA `6cd33e380d9d3dfd004a43458e25dfa10e4cc1193becde7cb6b29fb6643c5202`.
Compatibility/functional matrix has11categories/42source pins, SHA
`3e285dcd8f3e5a5ca1304778a4e047b9cea4725bb5f253736bf1d5e396a72e5c`.
They distinguish prior DBJ008 acceptance, current focused results, real boundary
proof and pending current-tree reruns. No additional uncovered fault contract
defect was identified. Final latency and strict integrated acceptance remain open.

Repair scope is evidence-driven and remains one DBJ009 package. A bounded fresh
256repository empty-registry/one64hex-capability profile found cold Library
33.8–45.2ms versus35.8–43.7ms with identical SQL shape; it does not establish an
orders-of-magnitude visibility defect. Independent actual-native64repository
claim/profile also completed normally (95.7ms), with no active writes. Therefore
request-time visibility, privacy and query deadlines remain unchanged.

The same bounded profile attributes about36%of200warm file-call time to recursive
copying's generic mapping checks on scalars. An ignored, alternating-order
prototype preserved actual9,388byte payload values and improved3,000copies from
.369–.375s to.219–.232s, freezing from.362–.373s to.174–.180s. Prototype proof
SHA `5036b94f4219d1e4e8221cccf82c3d6f28aad30b80cd2c532e8cf1725e79f61c`.
Library lane owns only `services/context.py` and new
`tests/unit/test_service_result_rendering.py`: exact built-in JSON scalar fast
paths, preserving independent containers and generic subclass/mapping fallbacks.
ADR167 was amended before implementation; INV002/024 semantics, bounds and
current-registry delivery fences are unchanged. No new architecture/dependency.

Faults lane now owns the five pressure files (borrowed exact packet2, no runtime
modules). Its correction must use actual-worker3attempt/.1s pending-frame retry,
fixed-version CAS with truthful ambiguous failures, safe error/commit journals,
and partial-count abort/drain. Twenty direct reader workers use24bounded
diagnostic SQL slots for control headroom; default baseline20 and formal HTTP
eight-SQL-reader/four-metadata-worker profiles remain unchanged. Human pressure
guidance was updated first. The next fresh pressure run is predeclared at10,000
samples/class to retain adequate measured overlap after the copy improvement;
the6000floor,10s/150progress/75CASminima,20/10Hzcaps and2000/1000ceilings remain.
Root alone integrates; independent lane reviews semantics/docs. All failed source
and fixture histories remain. No revised full-scale acceptance is claimed yet.

Rendering packet1 was rejected before import despite630passing cases: class
membership in its scalar frozenset invoked custom metaclass equality/hash and
could retain an empty caller-mutable UserDict. The substantive Root replay uses
both frozen source archives and isolated interpreters: old source exits0 with an
independent empty dict; packet1 exits1 on the intended isolation assertion after
the caller mutates its mapping. Proof SHA
`2df44a758454a23c42024824dff818c83217db00b9c26a7b2b505085ea96ad35`.
The first helper's raw UserDict JSON encoding failed before that assertion; it is
retained as a failed helper, not used as proof. A separate nonempty-case ABC-cache
failure is also not the accepted counterexample.

Corrected rendering packet2 uses only true `is` checks, keeps all other runtime
AST unchanged and adds an isolated snapshot/direct-copy metaclass regression.
Manifest SHA `7b73baa0e23ff677d2ed221b273f647eee85bd4be96d1205fc8c944addd14e61`,
tar SHA `4cf74e55c07958c222dfcb7f3353cce5963e43c850b547b8691327daa5afc76f`.
Root imported exactly two hash/mode-verified files; context.py has eight new
lines and no other runtime file changed. Root's actual631-case rendering/cache/
encoding/redaction/visibility suite passes30.76s with retained `.scratch/d9r3`;
private final631passes40.30s, Ruff0/full569file types0. Independent packet review
SHA `18fc0f19ebebbc6ce6f9341073ac540a95234cecbf08f41acffda04bc8b6fd7e`
confirms true-identity-only AST changes and real isolated regression success.

Pressure correction packet1 passes52focused cases but is not imported: Root
review found its first pending retry slept an extra.1s, while the real worker
retries immediately then waits.1s only between remaining pending retries. The
same five-file owner is correcting timing and adding explicit attempt/delay
evidence before replacement qualification. Actual twenty held SQL snapshots
already prove at least three native progress and three audit/version-confirmed
CAS commits through exactly four additional diagnostic slots. Current source
benchmarks and strict gate are still pending; no packet test substitutes for them.

Corrected pressure packet2 now matches the actual worker's immediate first
pending retry and single.1s wait between remaining retries. Its two timing tests
first fail against the withheld packet1, then pass against packet2 while comparing
actual JobWorker/JobClient frame hashes, attempt order and waits. Private final54
cases pass40.25s; Root54passes43.66s in retained `.scratch/d9p6`. Manifest SHA
`eea92b0fc0516c3773051629c6a888757d686269fe3f2eb15b18cc34a5cfb95f`, tar SHA
`2b5f317115a6a68455c23e588903391d5ecb17807592c84ef917dc40b48397d1`.
Root imports exactly five hash/mode-verified files; all runtime changes remain
only the eight context-copy lines. Root full Pyrefly0errors/30existing
suppressions/79warnings, full Ruff0 and1225formatted files. Failed test harness
attempts and both withheld packets are preserved, not treated as accepted source.

Fresh revised baseline2 now runs exclusively under4CPU/8GiB in
`.scratch/dbj-009-benchmark-baseline-2`,1000samples/class/phase/boundary.
The planned separate pressure2 uses10,000samples after baseline completes. All
1,230 non-agent inputs are frozen; source-set SHA
`4fa310b228164111af41c8ab6245b22c3455e6b3e7de857a3242ed150fa195b4`,
manifest SHA `f0ec14f179ee7b1a4178c67bb80da28fa4b15089525f356061d932931f1cc148`,
source archive SHA `2c82df7d9ec4dcb432dd106de194d54d603c938b995349d8a355db860631c106`.
No concurrent source edits or heavy validation are allowed. Revised baseline2
exited0 with all measured checks/full-scale shape passing; result SHA
`b80b32c0c51f2ce6562110d65273b5d30eb793f8dd998698c9200c88768ee12c`.
All measured requests complete without errors. HTTP healthy/source-blocked p95ms:
Library113.434/119.847, technical124.852/121.354, detail83.565/93.311,
files94.807/97.120; all fixed limits and outage ratios pass. The earlier failed
baseline1 remains recorded. This supports measured acceptance, not a claim that
all HTTP timings improved or that source observations prove current physical NFS.
Separate cold diagnostics remain failures where observed: startup17,754.754ms;
first kernel-cold Library/technical queries refuse HFAPI005 after1,004.946/
1,002.638ms; detail/files complete51.278/4.351ms. The inherited benchmark contract
specifies no cold latency or error-free target; these are retained failures,
not relabeled successes or omitted from the result. Formal measured phases have
zero errors. Maximum measured HTTP outage ratio is1.116628 against1.25.
All1,230inputs remain exact before the fresh10,000sample pressure2 launch in
`.scratch/dbj-009-benchmark-pressure-2`. Pressure2 and the DBJ009 strict gate are
still pending; baseline success alone does not complete this task.

Pressure2 exited1 through its normal failure guard: all20sequential Library
warmups and all1,071actual measured reads refuse HFAPI005;10,000were requested.
The first measured window lasts76.23s and contains72new progress/112CAS commits.
Whole lifecycle reconciles293native rows/293observations and285CAS/version/audit
deltas, producer exit1, no byte-proof and no invented terminal outcome. No HTTP
class ran. Result SHA
`720e9eec4439b7d75e2a543dd61a11bd82504ec1cd484666bdf30ae0e7772a7f`.
All1,230source inputs remain exact through both revised runs; end-manifest SHA
`524ecc0f460789fad9deceee9ac3e19de924dbe14ec0a1c42a430a3690f8aeee`.
The source freeze ends for evidence-driven query diagnosis, not acceptance.

Retained pressure2 inspection narrows the cause. Before native startup, both
baseline2/pressure2 have identical Library SQL/188-entry plans and about792/789ms
SQL time; both separately recorded kernel-cold refusals. Baseline then fills one
cache entry with1miss/1019hits; pressure has1091misses/no entries, no eviction or
epoch change. Library initialization does not rewrite projected catalog tables,
and reports do not grow capability registration. The uncached query already has
little deadline margin; no specific callback optimization is approved yet.
Independent static review SHA
`0aa10d521a9c82025050475824481a20bbf5a8ef53835070d7e1459bd8c999c9`.

Writer triage records WAL67,180,752bytes above the67,108,864limit,20active readers
at failure, peak22/24readers, queue peak1/8 and oldest reader1.883746s. Fast
native009refusals and the checkpoint branch strongly support WAL backpressure,
not a need for larger pools or queues; the exact branch for every refusal lacks
its own checkpoint tuple and is not uniquely claimed. True retry gaps match
the worker: first pending retry.0596ms, remaining wait100.336ms. Guard stops new
samples and joins the last in-flight read within.956s after producer EOF. Triage
SHA `208587db2de27e74f5aabcb0add3459aa29bb2449ce4abcce0bb22355df61e82`.

Next diagnostic is bounded read-only full-corpus SQL profiling on byte-copied
failed owned SQL/WAL/SHM, hashing originals before/after and never opening them
through SQLite. Actual tiny native claim supplies the credential cohort without
printing/persisting raw capability. Fixed1000ms no-cohort/native-cohort probes
retain refusal outcomes; one separately labeled finite5000ms attribution profile
is allowed only if necessary, never as changed product settings or acceptance.
The full-corpus clone-only probe now supplies measured cause: empty-registry
Library810.21ms/health14.45ms versus actual native64hex cohort974.53ms/health8.94ms,
identical77Library rows and row digest. Original SQL/WAL/SHM bytes/modes/inodes
remain unchanged and were never opened through SQLite. The1000ms profiled query
interrupts1003.68ms; the single separately labeled5000ms diagnostic completes
1209.24ms. It attributes166,956scalar crossings/242ms cumulative,37,649visible
calls/119ms, while JSON has only four memo misses; JSON parsing is not the target.
Probe summary SHA
`f69ac643e6546b02cd812a17374ebed02e69c3a07cde58b5a8372c8040d5c82c`.

Approved next step is a same-clone bounded prototype, then only if supported a
five-file package: `read_visibility.py`, `services/indexed_catalog.py`, existing
`test_read_visibility.py`/`test_indexed_catalog.py` and new
`test_indexed_scalar_visibility.py`. It must prove captured casefolded-registry
impossibility before keeping actual ASCII scalar checks in SQL, with actual
type/alphabet/bounds/NUL guards and original-predicate fallback. SHA40/pubID32
images are bounded. Generation remains arbitrary-length decimal TEXT; only a
credential alphabet impossibility proof may skip it, never a cast, truncation or
SQLite64 bound. Shorthex/numeric/space/whole-ID secrets, Unicode folding into
ASCII, NUL tails, corrupted values and registry changes need parity evidence.
Root amended ADR167/read performance guidance before implementation. No new
cache, dependency, schema, deadline, coverage, WAL or delivery-fence change is
authorized by this optimization. Human review3 is now historical; revised
contract/package review and new full-scale comparisons remain required.

The guarded-scalar prototype is rejected without runtime implementation. One
pair improved only4.1%; three alternating original763–856ms versus guarded
834–879ms/one raw SQLite1000ms interrupt show no reproducible margin. That pure
RO interrupt is an OperationalError, not an observed service HFAPI005 response.
All eight sites skipped correctly; static review found no hypothesized decimal,
timestamp-case or hyphen-range bug. All original files and result digests remain
unchanged. Review SHA
`67b9782691523e08b32930c4968b28f3c2f5127b55d4e35aba41a8237ac2d23a`.
Owned prospective scalar contract text is preserved under
`.scratch/dbj-009/rejected-scalar-contract-draft/`; the human pages were restored
from the exact attempt2 source archive before describing the actual repair.
ReadVisibility and its tests remain unchanged.

Per-expression counts instead identify78,732dataset-format checks. The plan
scans a whole generation's format index for each page row before matching its
publication. A one-marker RO prototype materializes the existing visible-format
relation once inside the same statement: three alternating fixed1000ms pairs
812.655→407.460ms,763.701→406.606ms,766.677→411.689ms. All six complete with the
same77row digest; format callbacks fall78,732→2,916 and all other site counts
stay identical. Source SQL/WAL/SHM hashes/modes/inodes remain unchanged.
Native prototype SHA
`1b7a1a58c0ece646cb1315c238c2474348a953bab2adc17ae701ff469799f1bc`.
No alternate CROSS JOIN candidate was needed or run.

Root updated ADR167/read performance guidance before approving a three-file
implementation: only `services/indexed_catalog.py`'s existing visible-format CTE
marker changes to MATERIALIZED, with `test_indexed_catalog.py` and new
`test_indexed_format_plan.py`. Required real SQLite regression bounds format
work by actual formats rather than page×generation scans and proves facets,
filters, cursors, coverage and privacy equivalence. This is transient same-query
reuse; no new persistent cache, predicate change, dependency, schema, deadline,
WAL/pool limit or authority change. Full fresh default/native-pressure benchmark
and strict gate remain required after integration; diagnostic gains alone are
not acceptance.

The exact three-file format package is now imported: manifest SHA
`1cdf7ef04e390227ebce0d9a8fa1ceeb7b68a0c343e0c5d6e366f3a159914cb7`, tar SHA
`cff68241dc74ac2d188084c0e10b20c44735d4d563df20af1e0ecf2d055d6bf4`.
Original-runtime regression really fails648format checks against36actual rows;
new real SQLite tests bound work across1/16/64row pages and current/retained
scope, comparing prior SQL facets, filters, empty results, Unicode, cursors,
global coverage and known-literal privacy. Private51targeted cases pass12.60s.
Its broader run records512pass/3fail: the mandatory audited-source pin needs
refresh and two CLI cases inherit daemon logging from earlier API tests.
Private isolated CLI12passes; none of these failures is silently waived.

Root reviewed the one-marker semantic delta and unchanged indexed TypeScript
port, then updates only the indexed_catalog source pin, indexed.response context
hash and regenerated source identity. Canonical JSON comparison proves only
`source_digest` and `semantics/indexed.response/source_hash` change;282definitions,
routes and operation results are identical. A prior direct tuple/list comparison
reported false route/operation differences and is corrected by the retained
canonical review. Unicode table and semantic-port bytes remain unchanged.
Current wire source digest
`fdf38db7ae7de53cd10f2cee7cc1a941fde864e4add25995d6759dba0bc21d70`, context hash
`b28f249ae5432679e9f716c4198a8c7c8274df7f54fa5913f196e3664e57e9c5`.

Root integrated qualification passes503indexed/API/privacy cases69.35s and all
12CLI cases9.27s in a separate clean process; all15module cases are exercised,
and the final unchanged default gate must still prove its normal ordering.
Browser units4624pass22.11s with no skips, full types0errors/30existing
suppressions/79warnings, full Ruff0/1226formatted, export/check-wire pass and
documentation alignment223human/35helpers passes. Exact commands/results/log
hashes are in `post-format-integration-exact-commands.json` and
`post-format-integration-checks.json` under `.scratch/dbj-009/`.

Independent three-file/four-wire-file review passes, SHA
`b8cca45846eb509f46c6dce84723cad92e535e51bae933cd809d70f714103217`.
Human review4 passes on nine pages:120old anchors,572links,30bash syntax checks;
SHA `d34eb4e6ef2da0c93d683225328b14cefb7f6f130867ac3cd138de8007cda1fe`.
No unimplemented credential-guard grant remains in the human contracts.

Fresh exclusive baseline3 now runs10,000repositories/1,009,834manifest rows,
1000samples/class/boundary/source phase under4CPU/8GiB; separate pressure3 is
reserved for10,000samples. All1,231non-agent inputs are frozen; source-set SHA
`5fe7f5ac1e1d449bbdb4783d7c962feb8a820e084d4baff41bf666e15b6884f0`, manifest SHA
`d9e399067536c9a308c4b6c87142f1e8165f5236174451a36cd00bb294ebd111`, source archive SHA
`c13c272bcf96d83debc475fbb33403887773f4bbc326b9731a764201c03d7ed6`.
No other heavy work or source edits run concurrently. These fresh full-scale
results and the strict gate remain pending; DBJ009 is not accepted.

Independent final human review3 passes on the revised four changed/five retained
pages:120old anchors/headings,572links,30shell syntax checks,15contract checks;
SHA `7a150b4005646c7a7242330a21dee9fbac7fcaa37adaa14655d2e8dd5427d3e5`.
The ignored gate runner's final independent review3 SHA
`77515912e9f939834abfe5c3df30df3da56b5d546cec986bd7a1c59c5a96940c`
binds runner `2e6a37d66d47cd3092884e57ccb49718fcb77f6d3aef49930765e3bc7cd2c7cd`.
It invokes the unchanged strict script, freezes/archives all inputs, compares
bytes/modes/inventory afterward and adds only a distinct fresh short owned
`--basetemp` to the exact backend and wheel pytest commands. Other uv commands,
test selections and profiles pass unchanged; inherited PYTHONPATH/test options
are refused. Separate runtime directories preserve backend evidence when build
tests start. Static review alone is not a gate result. Earlier prefix matching
was narrowed; a subsequent review's literal-text PYTHONPATH false positive is
explicitly corrected by its AST-based follow-up.

Independent final human review2 passes: four changed and five retained pages,
all120existing anchors/headings,572local links and30shell syntax checks.
Proof SHA `9108af0e22e78daa4aad370af58f2173bce3b2f697fef34402daf0c2caafe121`.
Earlier review findings were corrected before the freeze: the developer command
uses a short fresh owned Unix-socket basetemp and the pressure guide explicitly
requires6000samples/20reader workers. Existing recovery/archive/security bounds
and source-versus-installed limits remain intact.

Next: finish measured full-scale default and pressure comparisons on frozen
inputs, repair observed regressions without relaxing limits, complete required
actual UI/REST/CLI/MCP checks and the strict integrated gate. DBJ010 stays unread
until DBJ009 is accepted. Mutable detail: `.scratch/dbj-009/implementation-plan.json`.

### Third full-scale comparison and technical-read repair

Baseline3 exits0 with all required measured targets satisfied. HTTP healthy/outage
p95 in milliseconds is Library119.869/109.154, technical131.028/122.259,
detail84.772/95.448 and files98.597/96.909. Result SHA
`8013615d5a399798bd4dc7eadfd754087878db7a17b7a87337139c039dafb919`.
The retained cold diagnostics still produce Library/technical HFAPI005 at about
1004/1003ms; these are reported failures, not successful reads.

Pressure3 exits1. Its first Library class now completes all10,000reads without
errors, after20successful warmups, in44.623879s. Its actual read interval contains
313native progress commits and305configuration CAS Saves. This class satisfies
the declared count/duration/write minima. The second, retained technical-filter
class produces15warmup HFAPI005 responses and zero measured reads, then reaches
WAL67,110,712bytes against67,108,864. Its producer exits1; no terminal job outcome
or byte-completion proof is invented. Whole-run456native commits/434CAS Saves and
warmup activity are not technical measured-read evidence. Result SHA
`a936bdfe6892872caeeeec3fac61e8deee444a3199823b446a139ad0c7420db2`;
triage SHA `aa8e34a4ba2388049f99214b65fc17646613160b1208b8bd7c43e401bb7c8907`.
All1,231frozen inputs retain their exact bytes/modes/inventory afterward; end
manifest SHA `f6f3e4c8f312055b6e6f404a2567b0244803343479ad369c0de6d5d0bf3d9c59`.

Read-only full-corpus diagnosis preserves the original SQL/WAL/SHM files. The
technical query already materializes matching/facet relations: its fixed1000ms
probe interrupts, while a separately labeled5000ms attribution completes74rows
in1728.920ms with217,442scalar callbacks,88,568raw visibility checks,
78,252JSON checks and25,980variant checks. Attribution SHA
`3b6371b81efdc17b5e7accd19a019d1c0a5f35a23004bf19cd3579a8bfc8ae26`.
A SQL DISTINCT prototype yields only1–3% and is rejected. An ASCII shortcut is
also rejected because one alternating pair regresses. Neither reaches source.

Only prototypeB is approved: independent lazy raw-text and structured-JSON
proofs inside the existing64key/2MiB ASCII memo. Three alternating original
883/784/780ms versus731/736/724ms pairs retain exact rows;320differential cases
pass. Diagnostic assessment SHA
`56b1a48a3ce5d22cd3c5ad5c7ee2b69649d4cb1bdae72588f81535426b70df16`.
ADR167 and the read-performance contract were amended before implementation.
The three-file packet is imported with exact before/after hashes and modes:
manifest SHA `ffb522a3c58c8a37c95f65637ea00c0810e86b80150ec637d48a4e4a3eaf7366`,
tar SHA `bb936914212172514af3cd4a98e961b355320733f99afd6dd00375c15caed9c6`.
Pure predicates and raw registry/snapshot fences remain unchanged; JSON proof
never establishes raw eligibility. An unknown slot proves nothing and retains
neither a failed predicate result nor exception. Repeated failures reevaluate.
Private524broader tests pass107.26s; final12new SQLite tests, types and Ruff pass.
Root export check passes; integrated qualification and independent review remain
pending. Read-only timing gains are not acceptance under active writes.

The pressure3 empty-record fallback also incorrectly labeled warmup duration and
writes as a measured window. The imported three-file diagnostic correction makes
zero-read measured time a point after warmup and reports warmup/abort/run windows
separately. Root55tests pass51.93s. Its independent review identifies an inclusive
bound edge: an actual ACK at exactly that point could still count as work.
Review SHA `c45bd5d815a05b6dc30de31512bf3a2f6c30b043c0f0f9a80121a4ac223a6532`.
The prior class was still rejected for zero reads/duration; this was inaccurate
attribution, not false acceptance. A second exact two-file packet requires a
positive interval before counting commits, ACKs or Saves. Its regression uses
an actual retained IPC ACK timestamp, fails on the old helper, and passes on the
new helper while retaining positive warmup/run evidence. Private55tests pass
41.35s; full types and Ruff pass. Manifest SHA
`0babcf3751493fc8907402fe795c25af9271f81fe83c4328e0a33982908d4ad1`, tar SHA
`92d15f122b5a9e52d779ff7e0054aa378e287418c131431e8eadc82705485a4a`.
Root exact import receipt SHA
`369b11538b3b6741de3911db5c3ef961075c71812d9e51d59a0bae2e3bebf226`.
Independent review and current-tree focused checks remain pending.

A fresh owned full-size technical-only diagnostic is prepared before spending
another complete benchmark matrix. It uses the unchanged query deadlines,
native write rates, SQL/WAL limits,20actual readers and10,000samples; it selects
only the technical service workload and omits HTTP. Initial/cold diagnostics
retain all workloads, original assessment/exit status is preserved and the
artifact explicitly excludes full acceptance. No diagnostic run has started.
All workloads, both boundaries/source phases, fresh full baseline and pressure
matrices and the unchanged strict gate are still required. DBJ009 remains active;
DBJ010 is unread and stages3–5 remain draft.

Root current-tree qualification passes393focused SQLite/visibility/indexed/MCP/
benchmark cases in71.77s. Full types report0errors/30existing suppressions/
80warnings; Ruff check passes and1,227files are already formatted. Documentation
alignment223human pages/35helpers, audited wire export and diff checks pass.
Exact commands and log hashes are recorded in
`.scratch/dbj-009/root-memo-point-qualification-1.json`.
Independent B review SHA
`d5ce7cdd70bed56bc78b87fc0c70a2803804c003ec75ebb3a3426705dff3a7a6`,
point correction review SHA
`a7ea8513c94f09d0ee713aa1bc4e86d0e10fd2dc98beac0948ffcdf48a7c51bc`,
and diagnostic-wrapper review SHA
`6c4b111bcc657b0524215ec916044d1acd193b1a269cef1044ad8b05362a5684`
all pass without findings. These static reviews do not substitute for runtime
acceptance. The fresh technical-only diagnostic is now running with1,232frozen
non-agent inputs: source-set SHA
`2b6cb73a1fe207ae26e2192464f1767707958801f1fdd996b4cacf6d420db99c`,
manifest SHA `1a055119fb51affeb2ca7c7890d703bb9733d116ec6806705cbaaccdc0b3145b`,
archive SHA `7862c12c9767cb500a283b209d60aad132763192470d3c3b9c9abedfe36a4619`,
wrapper SHA `f4011c7682c6c3657df43ecc5afb0325b77cefdd9343513fc3b939088879769e`.
No other heavy checks or source edits run concurrently.

The technical-only diagnostic exits1 with an actual failure, beyond its declared
incomplete acceptance scope. All20warmups and all679completed measured attempts
return HFAPI005. The measured76.580184s contains77new native progress commits and
137CAS Saves; it is a failed partial sample, not the requested10,000read proof.
The importer observes WAL67,345,552bytes against67,108,864. Whole-run290native
commits and307CAS Saves reconcile to durable rows/version/audit; the producer
exits1 and is absent, byte proof is false, intent is unchanged and no terminal
outcome is invented. Early technical timing without native pressure was757.065ms.
Thus B's isolated gain is insufficient under actual contention. Result SHA
`a4f7e73511166524b6d245a316bc7616a476c40f9cc01b5683745b5873fd143c`.
All1,232source bytes/modes/inventory remain exact afterward, end manifest SHA
`d4258cab075e9365ab1cf1cb9a64402f8c6be62da683a2dd118f122396492767`.
Further structural query diagnosis now uses an owned read-only copy of this
failed corpus; no production state, timeouts, read slots, WAL limits, write rates
or acceptance minima are changed to obtain a pass. No new source repair has yet
been approved.

Human review5 passes without findings, SHA
`f1a17e571e8355d1918df7b534ac998917c133c6fc611c6cc41f448f4dd45d54`.
It checks nine current pages, preserves120historical anchors, verifies569local
links and syntax-checks30bash fences plus one TOML example without executing
commands. Prior review4's label of572local links is clarified:569are local and
three external SQLite URLs. The older artifact remains immutable. No installed
qualification or schedule-activation grant is implied.

### Exact failed-corpus diagnosis and rejected callback batching

An owned byte copy of the stopped diagnostic's SQL/WAL/SHM preserves all original
bytes, modes, inodes and times; provenance SHA
`54e6f0249870271e6ab7e6d79d03dd5696832dfbc62b7d4d33b1c99fdd794c9c`.
The original files are never opened by SQLite. Its job remains needs_attention
with an uncertain attempt; no hold or outcome is rewritten. The exact stopped
process's raw credential cohort was not retained by safe journals and remains
unknown. A fresh bounded native owner supplies a separately labeled new actual
paused cohort of one64hex literal and drains normally. On the copied full corpus,
health plus technical SQL takes835.717ms with that cohort versus776.744ms with an
empty cohort. These paused diagnostics do not establish active-write behavior.
Native artifact SHA
`e5b3ae57b1bf7641a48baefa1053dfe801086e550391ac157bafc73bf75e19c4`.
Different raw row digests across seed runs reflect their different tag observation
clocks; publication observations and manifest-chain/counts are unchanged. Clock
comparison SHA `d4f3e0e0e52a317cdb103b709ceeaba07cdba0f6b3ea1294710fdcfd8f874bcd`.
An attempted untimed row-parity helper fails before SQL because its system Python
cannot import hfcache; it is retained and is not counted as a query result.

A five-argument publication callback is considered only as an ignored prototype.
An independent real in-memory SQLite probe compares640pairs, including30injected
failures: all outer results, exception classes/messages and SQLite error codes/
names match. All40error pairs retain the actual HFAPI023 mapping. The callback
must eagerly compute all five original scalar decisions, including null
observation inputs, before applying the original Boolean expression. Twenty
internal traces differ for malformed BLOB-derived invalid UTF-8: tuple argument
marshalling fails before entry rather than after earlier scalar calls. This is
reported, not claimed as strict trace parity. Version1 remains immutable;
version2 result SHA
`a7bdf6674deae8048e959628e4861256f5e1ae8d2a8c5f28e0ff28810e6c7b8f`, summary SHA
`e75c5cb63258959d3f8f9b989de2245eb681095628cbff4f93f680f820f0f985`.

Three alternating paused-native full-corpus timing pairs are850.504→766.261ms,
766.903→809.604ms and753.951→747.205ms, all with the same74row digest. Although
crossings fall217,442→110,642, the unchanged217,442scalar evaluations show no
repeatable material latency margin. The candidate is rejected without source,
contract or pool-test implementation. Artifact SHA
`7d45d3845c23cf43125a419780170d60e0928fc2d93e7f29d9afd557813b81d4`.
The critical prospective cleanup requirement—remove any added function's exact
name/arity before pooling—remains a review finding, not an implemented feature.

Diagnosis now examines active writer overhead rather than assuming callback
crossing count predicts latency. Static inspection finds each progress append
revalidates the retained event prefix, up to256events, before its atomic commit.
Job detail does not reconstruct event history; repeated Library CAS is keyed to
one resource and does not clone all10,000configured entries. These are profiling
targets, not yet measured causal conclusions. A fresh small actual native/CAS
profile with per-thread CPU accounting is authorized; no source optimization or
new validation cache has yet been approved. Full performance acceptance remains
unresolved and the strict gate is still unrun for DBJ009.

The first22s small native profile drains but its summary helper then fails:
Python3.14 `inspect.signature(JobWorker)` evaluates a TYPE_CHECKING-only
ApplicationConfig annotation. Raw call/RSS/lifecycle journals remain retained.
A fresh second run uses safe metadata and succeeds in22.000109s, with266progress
reports,196CAS Saves, producer exit0, actual byte proof, unchanged intent and no
invented terminal outcome. All11instrumented source inputs remain unchanged.
Summary SHA `3e803ef026fac2e12a3655d0bd9d2d7c1fa46d3cea17b4cb6a5fea88d2dc365a`,
attribution SHA `960a10fe5db159c7af707d7cb934ffc2fbb961f465d451792f07019861204542`.
Per-thread CPU accounting finds36,218retained-event parses consume2.2276s,
81.02%of retained-prefix CPU and58.14%of report CPU. Retention/report median
latencies grow with prefix length while job-detail reconstruction stays nearly
constant. This is only10.13%of one core over the22s; instrumentation and the lack
of a full-size read prevent claiming it proves the deadline-failure cause.
No source change or new cache follows from this profile alone.

Next diagnostics are serialized: a fresh writable copy of stopped baseline3,
confirmed to have no existing native jobs/configuration owner, runs twelve cold
full-size service requests across paused/native/native+CAS/importer/all/paused
phases. Original deadlines, rates and lifecycle rules remain. A separate ignored
private tagged-event parser prototype may then compare strict JSON acceptance
and measured parsing cost. It must preserve all eight kinds, enum/timestamp JSON
semantics, malformed/duplicate-key behavior, raw prefix checks and current commit
guards. Neither experiment establishes full acceptance or authorizes source
implementation without measured gain and contract review.

The copied-corpus matrix's first attempt refuses HFAPI023 before any phase:
an existing database without its original `.owner.lock` is rejected before lock
creation, writer startup or native-owner construction. No native write/process
or request timing occurs; result SHA
`ff87c5d47dc78c00568730ebc4d7c504a9aa35ac6453f2836b1bf0bea9287d1f`.
Copying/rebinding a physical owner lock is not attempted. A second matrix uses
official fresh10,000repository/1,009,834file initialization and the unchanged
old runtime, with the same manifest chain/counts and a declared new tag clock.

Matrix2 completes and drains: paused-before883/853ms, importer-only827/807ms
and paused-after801/855ms pass. Native-only1011/1004ms, native+CAS1008/1012ms
and all-three1003/1006ms fail HFAPI005. Each failure interrupts SQL query2 before
its74rows return; no model-render/snapshot-exit failure is observed. WAL stays
about1.3–6.3MiB, well below64MiB. The captured one64hex native cohort remains
stable. Main-thread CPU is about788–875ms while active process CPU reaches
1120–1192ms. This isolates native activity from importer-only/paused cases;
it does not identify a particular scheduler/GIL mechanism. One producer drains
with70progress/35CAS, byte proof, unchanged intent and no invented terminal
outcome/errors. Result SHA
`a7eb41c53e0eae031cb1fd9d98540a75e565f84704e462d98c7ce5913271fbc5`.
Moving rendering outside the transaction is not justified by these failures and
is not implemented.

The private retained-event parser prototype passes2,429differential pairs
(248accepted/2,181rejected), with no accepted-language/output/error-category or
input-mutation differences. It preserves strict JSON enums/dates, all eight
kinds and duplicate/malformed/coercion cases; the public schema is unchanged.
Interpretation SHA
`250bd1c634112ce8c174f6d1c394b75d76d135817de9326b784b9d28835ed425`.
Three alternating9,300parse comparisons of actual retained bodies take
471.45→171.36ms,478.21→167.47ms and475.53→159.74ms, with matching counts/checksums
and preserved source/original fixture identities. The measured63.65–66.41%
gain is parser-only, not full-size deadline acceptance. Assessment SHA
`2d57a5eb849e0c7cc75ba7444149543444f692217a7cc44f6c9a3f6d3fec66b8`.

ADR168 is amended before approving a four-file private implementation:
new `job_event_parser.py`, one retained-prefix call-site in `job_observation.py`,
new parser tests and existing observation regression tests. The helper returns
only validated job identity/sequence; private subclasses never escape. Every
prefix row and current header/floor/order remains freshly read and checked,
original bytes remain evidence, and the independent current nonsecret COMMIT
guard remains. No new cache, schema, dependency, invariant or authority is
introduced; INV002/024/025 and ADR168 retain their guarantees. Qualification
is now being prepared in the isolated checkout; PRIMARY runtime is unchanged.

The callback-batching candidate remains unimplemented. Matrix2's active-only
failure provides a different diagnostic question from its rejected paused
timing: fewer Python crossings may matter under native contention. Any reopened
prototype must be labeled active contention, retain all previous failed/no-gain
results and preserve its exact five eager predicates. Separate-database CPU
isolation, if used, cannot prove same-writer/WAL behavior or acceptance. Fresh
same-database full-size qualification and the complete matrix remain required.

The active callback-batching diagnostic also fails to justify implementation.
Its separate-database setup runs a real native/CAS producer in the same process
as the full-size read-only service. All six original/batched cold requests fail
HFAPI005 inside SQL at the unchanged1s deadline: original1006.93/1011.47/1004.32ms
versus batch1008.66/1015.15/1011.36ms. No successful row digest or gain is claimed.
The real producer drains with68progress/52CAS, byte proof and unchanged intent;
all connections close and callback weak references release after each request.
Original files and copied main-file identities remain unchanged. Result SHA
`dc0dcd2af657594bce225a1b20b61c8c2f940affe9ae9add9a47518d5ac7b697`.
No batched callback, cleanup-list change or speculative contract is implemented.

The private retained-parser four-file packet is imported exactly: manifest SHA
`e7d4fd20bc0ec335e955d1f5e065fd252a562a58ac5a470b08df9f1c002d8f79`, tar SHA
`a52e402de7579da5bd2d8e98093f47f93b65404d84a42d283beb51621b6b159e`, import receipt
SHA `7daf45faf401fcb9cbf98a678baee06baef68aadc34f3c789df89a1f65c982cc`.
Private qualification passes180cases45.35s and final40parser cases1.70s after
test-helper lint cleanup; explicit574file types, Ruff, format and wire export
pass. Failed attempts remain recorded in the manifest: an initial SQL future
schema mutation is blocked by native CHECK during setup; it is replaced with
an admissible unknown-future-field corruption. Test-helper type/style errors and
an ignored-worktree project-pattern type invocation are corrected, with the
latter explicitly not counted as qualification. No new suppressions are added.

Root current-tree qualification passes249parser/observation/controller/state/
progress/native-fault/model cases in51.77s. Full types0errors/30existing
suppressions/80warnings, Ruff0/1,229formatted, documentation223pages/35helpers,
wire export and diff checks all pass. Exact commands/log hashes:
`.scratch/dbj-009/root-retained-parser-qualification-1.json`.
Independent package review SHA
`d2342b73b9c240c3b74ac6ab197ed47713fa1d4af1c68ddaf23457a5d46afa38` passes;
human review6 SHA
`fb3ae2cb60a6cdea2c54efd585ac0e9e101dfde3b12890fb9afd5e1aa8e54977` passes with
all prior anchors/local links preserved. Development guidance includes the
new strict-JSON and real corrupted-prefix checks. No wire/schema change occurs.

A quick separate-database isolation using the qualified new parser still fails
all three early native/CAS cold reads1003.85/1004.09/1009.67ms inside SQL. Paused
before901.26ms and after804.22ms pass; the observed history grows only0→36progress
events, so late256event parsing alone does not explain this failure. The producer
drains normally with36progress/26CAS and byte/intent proof. Result SHA
`8b4e09dc0ed7d737047f14436ff1a913a1cc69febfe8a5653b0d7b151f8d6554`.
The parser is a measured reporting improvement, not a claimed deadline fix.

The prior untimed row-digest comparison is now actually completed with the locked
private Python: exactly26search-row tag observation clocks differ, and after
normalizing only that field all74rows/other fields match. Proof SHA
`2105548715701810077cdd5edc24d5e72eff9e518aa5f1441f55f3695a17a6a1`.
The first system-Python import failure remains retained and is not query evidence.

Next ignored candidate removes Python calls only for exact empty JSON containers
in the two coverage-header checks. Their existing structured predicate returns
true even if a raw registered literal matches container syntax, because a parsed
empty container has no keys/values. All nonempty/malformed/scalar/NULL cases must
retain the original predicate/error behavior, with unchanged outer coverage and
current visibility fences. Static proof, real SQLite differential and actual
native contention timing precede any source approval. Full acceptance is still
unresolved; no deadline, rate, WAL/pool bound or required check is relaxed.

### Further rejected SQL candidates and protocol construction attribution

The exact-empty-container candidate passes1,020real SQLite differential pairs
with matching outcomes, exception classes/messages and error codes, including
NUL, Unicode, malformed headers, BLOBs and wrong scalar types. Proof SHA
`dc494d34bcbca20cd742c6740655fea036e114de266e800867a46826c07ad139`.
It nevertheless fails all six active1s calls: original1011.75/1003.28/1004.21ms
versus CASE1004.41/1011.90/1003.35ms. Paused controls pass. The real separate-DB
producer drains with70progress/53CAS and unchanged byte/intent proof; no source
CASE optimization is implemented. Result SHA
`8af5ac75e1135f33e2a054192310c1eaf5220a174f83d5eef720937ca126a3af`.

A refined SQL-native hex proof also passes1,428real SQLite pairs, retaining
frozen literal filtering, Unicode casefold, explicit NUL/type checks, exact
SHA/publication lengths, unbounded canonical decimal generation and original
fallbacks. Proof SHA
`9d640f7b31bcf81687184a307a02d4c1b8b563f183ed4daa48a1a3b0d980ba0b`.
All six fixed1s active calls still fail. One separately authorized5000ms
attribution pair completes74identical rows: old1193.65ms versus guarded1208.68ms.
Those diagnostic completions are not acceptance or replacements for the1s
failures. The producer drains with98progress/74CAS and byte/intent proof; all
original files remain unchanged. Result SHA
`f5301eec24e59015dbb25d53062bc1074b9b80ac376d4065f2b578332bb5b6ab`.
No SQL-native guard, private query parameter or speculative contract is implemented.

The next concrete profile examines repeated protocol TypeAdapter construction.
The22.000184s actual native/CAS run completes275progress/194CAS, drains with byte
proof and no errors, and preserves all reviewed source pins. Its three selected
constructor intervals are disjoint: WorkerRequest231.362ms CPU, capability SHA
44.491ms and expected-digest SHA78.424ms. These are substantial fractions of their
individual decoding functions but only354.277ms/1.61%of one core over the active
window; no claim that they alone explain the cold deadline failure is made.
Completed source/log/lifecycle evidence is retained under
`.scratch/dbj-009/native-codec-profile-1/`; the verified stopped process is not
restarted after the continuation. The proposed optimization reuses only compiled
fixed schema metadata; it must still validate every frame/capability and perform
the original fresh digest/HMAC and current peer/SQL checks.

Independent review rejects two ignored codec prototypes before source changes.
The first adds an `adapter` local, allowing previously unresolved generic schema
names to resolve as None; the second removes that local but adds a helper global,
again broadening generic bare-name resolution. Actual counterexamples remain in
`.scratch/dbj-009/protocol-adapter-counterexample-review-1.json` and subsequent
versioned reviews. A third prototype stores fixed original authority/adapter pairs
on the existing decoder function and performs identity-only selection in a
generator, introducing no new module-global or caller-local names. Unknown
authorities keep construction in the original caller before canonical encoding.
Rebound aliases without matching metadata fall back to fresh construction.
Private newly added metadata attributes are not claimed to be indistinguishable
under arbitrary Python reflection; production wire callers use fixed schema
objects, with no remotely supplied authority path. This scope does not relax any
wire input, role, credential, namespace or current-state check.

The third ignored prototype has339sequential and300concurrent matching cases;
independent review precedes micro-timing and any actual native/read diagnostic.
No compiled-protocol source repair has yet been approved or imported. All full
performance matrices, strict gate and DBJ010 acceptance work remain required.

The third codec prototype passes the strengthened339case/300concurrent matrix
and an independent23case/AST review. Five alternating micro comparisons reduce
WorkerRequest decoding CPU438.565→36.741µs, capability digest86.872→4.731µs and
capability validation166.387→8.607µs. Setup/compilation is outside those micro
loops; every input is still freshly validated. Timing SHA
`c2734bf3b4c72493609f9a553635c3539eba0f58e80f062dc00256ef4806a7cc`.
An actual native/CAS separate-DB diagnostic verifies the three selected functions
and hot imported aliases are really replaced while schema identities remain
original; the separate worker interpreter retains original source. All three
fixed1s reads nevertheless fail in SQL. One separately labeled5000ms completion
comparison takes old1316.55ms/candidate1289.04ms, both above1s, without repeatable
deadline gain. All owners drain with byte/intent proof and source/original-file
identity preserved. Final summary SHA
`7683ccc0ecd5a81ddf8a26710f59f3c2c7771276040466c0f49f9f5ba7bf3b01`.
No protocol-cache source implementation is justified as this deadline repair.

A separate ignored prototype then tests whether completed pure scalar visibility
proofs can outlive their SQL snapshot. Its one controller-owned dictionary admits
only exact ASCII strings up to64characters, with131,072entry/eight-MiB character
payload bounds. Opaque epochs, registry→memo lock order, stale-ticket rejection,
compute-outside-lock and close fencing preserve current scope. It retains no
query result, membership, absence, authorization, exception or failed-predicate
decision. Existing local256scalar and64JSON memos remain. This would change the
current snapshot-local lifetime contract and requires an explicit amendment before
source if justified. Independent static reviews and7,656callback differential
pairs/9boundary checks pass; differential SHA
`b03a6dc5d63de2a2bc4e8b7b3c78e7d3384c5e57a6a698404451e5cab5190269`.

The approved empty-memo experiment starts within actual native/CAS pressure and
runs twenty fresh services/connections/current SQL requests with the original1s
clock, including binding overhead. All twenty fail HFAPI005, despite calls3–20
having zero shared misses and about62,400hits each. It retains62,428proofs/
2,129,647key bytes, then clears and disables on close. Original paused controls
889.37/817.10ms pass. Native226progress/175CAS drain with byte/intent proof;
all raw delivery guards, connection closures, original source/data and unmodified
worker assertions pass. No request is omitted or renamed successful. Summary SHA
`99a65bac7b41dc771affc9141b1e077804a7e536113ecb447a6702acc8263b0c`;
independent negative conclusion SHA
`449de6ab55cb61770a7f52023c7f3c6e12f3d127a43889c490bf54b7eab17dfc`.
No shared scalar memo or ADR167/INV024 lifetime amendment is implemented.

Further diagnosis is limited to a static proposal for temporary application
interpreter scheduling measurements under the same resource/query/worker bounds.
No OS scheduling, host security, cgroup budget or database-worker capability is
changed. Six fresh interpreter arms compare the unchanged5ms interval with1ms,
each with two paused controls and three active native/CAS reads. All eighteen
active reads fail HFAPI005; all twelve paused controls pass. Normal owner drain,
byte/intent proofs, exact original source/data and interval restoration pass.
Matrix SHA `a04adef38a05ad6ed30a0546c3ccf5ccde124daddcbe5d1848e8a3c17ec5b34e`;
summary SHA `bdd9e5e27546d504898829f2c29e07b14b98aad42aedb95d3e27fcfa6317e9f5`.
The clipped failures do not measure completed-query cost or establish GIL
causality. No interpreter scheduling policy is implemented.

The next bounded ignored-only experiment compares effective per-connection SQLite
reader pager settings with a32MiB advisory target. Memory-only inspection reports
SQLite3.53.1,4096-byte pages and cache_size=-2000, but retained-file defaults must
be read on every actual diagnostic connection; no baseline value is assumed.
Proposal SHA `6066159e6c4b049b163b752e1b0f35c6355ad277529a7814c6b9d49ad01f357e`.
Three fresh-process pairs retain the original1s setup/query deadline, current
scope, SQL, worker rates,4CPU/8GiB limit and all source/data/drain guards. No mmap,
database-header setting or source mutation is authorized. Independent exact-helper
review is required before timing. A future general reader policy would need
separate memory qualification: backup sources can coexist with a full idle reader
pool, producing up to twice the configured reader count of pager targets, plus
destinations, writer, SQL temporary work and Python memory. The advisory target
is not an aggregate memory bound. Exact helper/package review passes before
launch; review SHA
`5b0c0c7dcf74ac50aac95ac1f3dc2495cb6fac6f0d4aded4708712194d56f01d`.
All six arms complete: all nine original-setting and nine32MiB active reads fail
HFAPI005 in query2; all twelve paused controls pass. Every connection reports
the actual original cache_size=-2000,page_size=4096,mmap_size=0; candidate readback
is exactly-32768 with unchanged mmap. Setup remains inside1s and all source/data,
current-scope and owner-join guards pass. Matrix SHA
`b8f6a02c7ed46477e2f5a9ccbb970547934ec5eb1d0b46bc3ce72300ac8a78bf`.
Candidate arm peak RSS is187220–187900KiB versus155504–155564KiB original;
clipped failures do not establish completed-query speedup. No reader-cache policy
is implemented. The copied read-only facade preserves its original limited
settings rather than claiming full ReadIndex startup/WAL qualification.

A separate static investigation considers same-statement reuse of repeated
scalar visibility proofs without changing their snapshot lifetime or pure
predicates, and exact-type guarded constant proofs for equality-bound filters.
All required full comparisons and the strict
gate remain pending; DBJ009 is active, DBJ010 unread and stages3–5 draft.

The ignored same-statement SQL prototype now has functional evidence, not source
integration. Its original publication selection joins and WHERE remain in one
materialized relation. Separate generation/time proof relations admit at most64
exact BINARY TEXT keys each, with64database-encoded bytes per key; unadmitted,
long, NULL and non-TEXT values retain the original predicates. The two proof
relations bound encoded key payload to8KiB plus overhead; the additional wide
publication relation is not64-row bounded. The original timestamp rendering is
unchanged. Equality-bound bits reuse requires both the row and parameter to be
SQLite INTEGER and exactly equal, with the original predicate as fallback.
The prototype's UTF8 wording and weaker optional bits comment are superseded by
these qualifications; retained proposal bytes are not rewritten.

The fourth memory-only driver passes1,643statement cases and168dynamic row/bind
cases against actual projection DDL, with explicit adversarial ANY-column mirrors
for otherwise rejected corrupt scalar storage classes. Its1,638core cases include
1,308successful queries and330matched errors across original, proof-only,
bits-only and combined SQL. Expected happy rows, selected invalid-UTF8 failure,
scope exclusion, UTF16LE/BE,72-row/64-key overflow and same-SQL bind/cohort reset
checks pass. One hundred matching bits rows invoke the bound predicate once;
EXPLAIN and a single registered callback confirm reset on4→8→4 executions.
Result SHA `f3cbcf228c742fe20b7bf06c1018f836ddb158abad4d9a34e863e178f4086e5e`;
prepared BASE SHA `734a4f6eb9e25e7e67e787683f1093e34704b3f4e29e9402b7dd821cfeb24ef9`;
corrected bits file SHA
`f04b3c78705a6f2802f368874e8d84172185c02af2fe3561f6473b958873a75b`.
No retained corpus, source, runtime policy or performance acceptance is changed.

Prior memory drivers/logs remain: attempt1 has a fixture INSERT placeholder
mismatch; attempts2/3 identify a sensitivity fixture using an uppercase timestamp
literal rather than capture's casefolded cohort. The corrected driver folds its
synthetic literals and asserts expected success/error/sensitivity independently
of differential equality. These were harness failures, not candidate mismatches
or passing checks. A reviewed, bounded fresh-process load comparison is next;
the full matrices and strict gate remain required.

A separate small memory witness validates canonical DTOs and expected results:
bits4 returns one search/Library row, three retained publications and one value
each in the format/method facets; bits8 returns no match with identical global
coverage. A folded timestamp credential withholds the publications while retaining
the repository count. Explicit selected-invalid, unselected-generation,
secret-repository and orphan controls preserve outcomes; safe error categories are
recorded separately. One fixed pure callback and the same SQL execute4→8→4 with
results1→0→1 and one callback invocation per100matching rows each time. Witness
SHA `9c1ff30a598571cdb0acbe21c4ce7168af4f54d705bb91a59bdbf098730a0df4`.
The earlier functional driver, all source and SQL proposal pins remain unchanged.

The exact six-arm/30-read SQL3 plus guarded-bits diagnostic is completed and
fails the deadline hypothesis: all nine original and nine candidate active reads
fail HFAPI005; all twelve paused controls pass with identical74-row digests and
the same16bindings. Independent exact launch review SHA
`3a18d6285aae5a99831071e4f2ee6df225eb975de53e3324958ad3d1c9e646f4`.
All216progress/162CAS, byte/intent proofs, normal owner drain and exact restoration
of original SQL objects pass; all13processes are absent. Source212-file identity,
original owned SQL/WAL/SHM, current delivery guards and default pager/GIL remain
unchanged. Candidate arm RSS178928–179044KiB versus155484–155812KiB original
records the additional temporary materialization cost. Matrix SHA
`547d39d2c40407d0362ad53f5b5a6510e90866b9cbd52bb7331012cd79b6eb5b`;
summary SHA `faae7e8cc23d49abc54b19cdc4e43459b28a1e8c718e02eef50ff1738baf9f06`.
No source/contract integration, extra query or longer-deadline attribution runs.

The next investigation is static only: determine whether completed pure scalar
proofs from the earlier controller-cohort memo can reach native SQL lookups through
an explicitly bounded, controller-generated JSON bind. The earlier zero-miss
diagnostic still crossed the Python UDF boundary, so eliminating misses alone did
not establish a fix. Any such reuse must retain exact type/BINARY identity,
unchanged fallback, fresh authoritative SQL selection, opaque cohort/stale/close
fences and current raw-registry delivery. It may retain completed pure booleans
after a later query fails, never query rows, membership, absence, authorization or
exceptions. Entry, encoded-byte, bind/value-limit and per-request memory bounds
require concrete review; no source lifetime or authority change is approved.

Static review identifies two admission/lifecycle requirements before any such
prototype. Capture only a cheap opaque cohort ticket before the SQL reader lease;
defer large snapshot copies/encoding until after existing reader admission and
only a catalog SQL miss. Source SQLite value length is capped at the configured
result-byte limit (default8MiB), so raw-key bounds alone are insufficient: JSON
escaping and punctuation need an independent encoded-byte cap.

CPython cached statements retain bound values after reset; a closed cursor does
not prove that an idle connection released a multi-MiB JSON binding. Prospective
source policy would retire any reader handle that actually binds a proof payload,
preserving transaction/UDF/deadline cleanup before connection close; ordinary
non-proof and result-cache-hit leases retain pooling. The existing copied-DB
diagnostic already closes each actual request, but does not prove the future real
pool policy. Connection close releases statement ownership, not physical memory
zeroization. Native keyed lookup plans/index counts, exact type/fallback behavior,
encoded bytes, total live copies and close/cohort races remain unproven. No SQL,
runtime policy or source change for this hypothesis has run yet.

The ignored stateless transport now has memory-only evidence. Its second helper
enforces a4MiB encoded export cap, but EXPLAIN finds one correlated proof scan in
the matching-variants branch. A preserved successor leaves declared INTEGER
bits/total-byte calls entirely original and wraps only fixed TEXT sites. The
successor matches40mixed scalar/type/BINARY/budget cases, including False versus
miss and selected invalid-UTF8 errors, and a hand-checked five-row full catalog
result. A synthetic62,428-proof object encodes2,434,693bytes; this is functional
input, never a seeded load-test cache. Composed SQL is16,957bytes with17bindings,
within the existing32KiB SQL/default8MiB value limits. Lower1024-byte controls pass.
The full plan has17keyed proof lookups, zero proof scans and41total autoindex
cursor instances; materializing JSON once does not imply one transient index.
Native parse/index cost and aggregate memory are not performance-qualified.
Result SHA `eef4d313fe580a0d49b74ad91208fe622d9328d22d0cc32ff2d3c43fc673db28`;
helper SHA `008d3801a26d30d95a945f619f0291f523f0a01d36f31c7b4366a76cb81b457d`;
independent review SHA
`ae34a1963729016ef6f85821a8ad7110b98d553f7fe2d5f45e6b2761650e4e66`.

The next ignored memory prototype must combine those fixed SQL strings with
completed scalar-callback proof collection and the previously reviewed cohort
fences. Admission is narrower than all ASCII: exact printable ASCII TEXT of at
most64characters and exact booleans, with explicit entry/raw/encoded caps; other
values retain original behavior. At most one nonempty export may bind per lease,
so multiple cached statements cannot multiply retained payloads before close.
Prospective source retirement also requires explicit cursor close rather than
assuming CPython reference-count timing on every supported interpreter.
The proposed actual experiment has original paused controls that never collect,
then an empty memo created inside actual native/CAS pressure and twenty fresh
services/connections with the unchanged1s clock. Only completed proofs from prior
actual requests may enter later binds. Body-cache hits, pre-lease large exports,
per-row Python native-hit instrumentation and invented hit counts on interrupted
queries are excluded. No actual retained-corpus run or source integration is
authorized for this new prototype yet.

The ignored bounded collector's first memory gate passes39checks without failed
attempts. It preserves the original local256scalar and64JSON behavior, records
only completed scalar local misses inside the actual collection scope, and never
serves Python shared hits. Tests cover first empty/frozen exports and unchanged
sixteen bindings, False versus miss, mixed native lookup parity, completed facts
after a later SQL failure, no exception/JSON/variant collection, subclass fallback,
reader admission, stale capture/completion/ABA/cohort reset, close during export,
raw-case delivery independence, earlier origins and one nonempty binding per
lease. Exact printable escaping, entry/encoded caps, actual SQLite1024-byte
length limit with760-byte export, and original absolute deadline HFAPI005 fences
pass. These caps exclude object/fragment/tuple/join/native-index overhead and do
not establish a32-reader memory qualification.
Collector SHA `f3d38d22845f6cd03868c5a73cedea9229bec69848b287bf7b83d1ecef874683`;
result SHA `fef7a93f7a360de0ae12d6c4f1206fd9f74251496b69590a8abc0d898dd4c093`.
Independent concrete review passes before any actual launch. The exact22-read
helper/package is being prepared; no retained performance or source adoption is
claimed by the memory gate.

The exact native-JSON actual experiment completes22reads and fails: all twenty
candidate reads return HFAPI005/SQLITE_INTERRUPT during execute/fetch; both original
paused controls pass946.80/796.30ms with identical74-row digests. The memo grows
from genuinely empty to61,265completed actual-origin proofs,2,394,741encoded bytes
and2,088,415raw-key bytes. The first export is{}; all later origins precede their
request. Fourteen interrupted attempts observe zero scalar Python fallbacks, but
this does not establish complete-query hits or index-build causality. All232native
progress/175CAS, frozen intent, byte proof, normal drain/full joins, Source/raw
identities, defaults, private module origins and final guards pass. The memo is
cleared after joins; unit/PIDs are absent. Exact result SHA
`610d6c59dd2b9ecdb47404518e72ded9430d2d69e34cfc5542ea672478c80038`;
summary SHA `f640d141f081d65d36c061c935c143e187fe7c79ace85a31bb4351e6a7bca55c`;
independent valid-negative review SHA
`94d3ad4b334e74ab4ceb87772808b26dd166987b153a9b2672233bd8335a2ad7`.
Launch packages1/2 remain unlaunched: exact review corrects post-save identity,
settled native/control and actual module-origin guards in package3 before running.
No source/lifetime contract amendment or extra retained query is implemented.

Next attribution is limited to memory-only completed micro comparisons of the
existing tiny original/native lookup queries with synthetic bounded proof input,
not acceptance or an actual-cache warm start. A separate memory/static feasibility
question asks whether one trusted private PRIMARY KEY working index can replace
repeated automatic indexes without disabling query_only, creating host files,
using shared-cache mode, adding dependencies or exposing worker SQL. Any serialized
working image would be generated only from completed controller proofs, remain
derived RAM data and require explicit binary/heap/attachment/authorizer/close and
source-contract review. No product source or actual-corpus experiment for that
alternative is authorized yet. Full performance matrices and strict gate remain
blocked by the unresolved active-load read failure; stage2 is not accepted.

Completed memory-only attribution retains the1s SQL guard and identical five-row
results across three fresh-connection pairs. Original wall24.09/17.74/22.94ms
(median22.94) compares with native JSON345.40/275.71/274.35ms (median275.71);
thread medians22.48/272.77ms. Synthetic62,428keys intentionally do not match the
tiny catalog, and both sides make35fallback calls. Setup/encoding/BEGIN/close are
outside this measured region; prepare/bind/execute/fetch are inside. The extra
combined work is demonstrated, but individual parse/index/compile contributions
and full-query timeout causality are not isolated. Source24 versus native41
autoindex instances remain recorded. Result SHA
`0df7f0bd6c99c92f49f8c58fba9c7fc4fa8df07cf8032b0677ddd1410711aaa5`.

The preserved fourth private-index memory fixture passes28checks: a trusted
62,428-row image is2,850,816bytes/696pages; direct schema-qualified WITHOUT ROWID
PRIMARY KEY lookups retain identical full/mixed results,17proof PK sites, zero
proof autoindexes/scans and24total baseline autoindexes. Query_only remains1;
trusted pre-BEGIN setup permits ATTACHED1 only for fixed:memory: then restores0
before the original final authorizer. Both attempted lazy hydrations after main
health/final authorizer failSQLITE_AUTH. This is not permission to add a lazy
authorizer corridor. Source filemode=ro and a preallocation page cap are not
proved by this memory gate; CPython deserialize uses RESIZEABLE, not intrinsic
READONLY. Earlier fixture attempts are preserved (guard DML left a transaction;
two literal-reference-count expectations were wrong). Result SHA
`103a7c40660dce60ad40c3b855af18ec1f88cf93ab0a89cd0e89b375b5cc44d3`.

Further authorization is limited to ignored memory PK micro comparisons and a
bounded image adapter around the frozen collector, plus a small new owned-file
fixture to prove actual URI mode=ro/query_only/authorizer/write-denial/close and
byte/mode preservation. No existing archive, earlier corpus or production data
may be used for that fixture. The adapter needs a4MiB serialized-image and builder
page cap, current epoch/export-only cache, and original-deadline checks around all
builder/serialize/copy work after reader admission. Eager pre-BEGIN preparation
is only a diagnostic model; its extra work on potential cache hits still needs
source design and measurement. Exact22-read helper preparation may proceed in
parallel, but no actual large-corpus launch or product source change is authorized
until coupled functional and exact-helper review pass.

The private-index memory micro completes all six paired queries with identical
five-row results. Original query median20.04ms compares with PK27.61ms; hydration
median0.619ms and combined query/hydration median29.55ms. Trusted image build,
validation and serialization cost277.01ms (not excluded from first-use accounting);
the reported first-use sum is306.55ms. These components do not establish full-load
latency or isolate serialization alone. Builder page cap1024×4096 is applied
before insertion; actual696-page image remains2,850,816bytes within4MiB. Result
SHA `1dd413836e58ac40fa7c64f6e154a9780d07791dce41069e35c32b0d4d809934`.

The first coupled adapter memory gate passes24checks: original five-row results
across three real tiny queries with images0/16/16completed proofs and scalar
fallbacks35/3/3; first image stays frozen, subsequent images use prior actual
callbacks, one current epoch-tagged image is reused, and no Python shared-hit
shortcut serves fallbacks. Stale/close/publication/deadline fences, one preparation
per lease, typed/False/miss behavior, page overflow to a complete empty fallback,
actual1024-byte SQL value limit versus the separate image cap, fixed UTF8
diagnostic scope and sixteen actual query bindings pass. Cached old image data
can remain tagged but unusable until adapter access/close; this is bounded and is
not physical zeroization. Result SHA
`8f412abd710ba093dbd87275c4c00f918aaf37e200bf84e4d9f4164bcfbd68c8`.

Fresh owned-file qualification passes39checks under
`.scratch/dbj-009/native-proof-owned-ro-2/index`: Source ReadIndex creates all
canonical migrations and valid tiny data via its normal writer, then closes.
Actual URI mode=ro with Source settings/NO_CKPT preserves query_only1 throughout
trusted preparation. Three coupled1s reads preserve exact five-row results with
images0/16/16 and fallbacks35/3/3. Main/proof writes fail READONLY before the final
authorizer and AUTH afterward; ATTACH and PRAGMA query_only=OFF are denied.
All proof handles close and main bytes/inode/mode0600 remain unchanged. First
owned fixture attempt is preserved separately: an expected six membership rows
was a harness error against the actual three accepted rows and failed before RO
queries. Result SHA
`f1ed978221fd900804a3408906ce107b90465f2abcee25585cf210e59c0197b2`.
Independent functional review passes; the exact actual-load package still needs
guard review. No product source, existing archive or earlier corpus is mutated.

After continuation, Root revalidates unchanged HEAD6c0d24c/current sources and the
unrun package, then obtains independent exact review
`c3949b03358b17b8cd2fb1e253385570cc296094ba597c407c951b3e4d0f349b`.
The approved PK experiment runs exactly22requests under the original4CPU/8GiB/1s
bounds. All twenty active reads fail HFAPI005 and both original paused controls
pass. The memo reaches62,429completed proofs/2,441,802encoded bytes, and reused
image preparation is about0.5–1.1ms; several first-version builds cost313–478ms.
All215progress/165CAS, byte/intent proofs, final guards, original/source identities,
normal joins and cache clearing pass. Probe/worker PIDs are absent. Result SHA
`c2abc3e99d04056edce37681ae662df4b6135e44975a1d08559ee27de59437cd`;
summary SHA `d16b0157433be04c206f7ebc8deb14ec02f3c3eac0783c145bb95c1c28b85395`.
No experimental controller memo, private attachment or query rewrite is adopted.

Two independent current-contract audits then reconcile the acceptance boundary.
The testing reference explicitly requires measured requests after declared warmup
and reports cold behavior separately; neither DBJ009 nor the human performance
contract adds warmup-under-native-writes as a target. Current harness nesting
places warmup inside pressure.window, a stronger startup scenario. Ordinary
finite warmup after actual claim/grant/cohort registration and before native/CAS
measurement is therefore permitted without changing any target. Every previous
run with measured errors remains failed under its original procedure. First-miss
technical queries during native load may still return bounded HFAPI005/HTTP503;
this is an explicit material limitation, not passing cold responsiveness.

Root clarifies ADR167/performance guidance before updating the benchmark. The same
real owner/cache, importer, source-denial/health phase and ordinary requests warm
the profile; measured requests then run under actual native/CAS pressure. HTTP
uses a separate warmup-only load driver against the same authenticated server;
actual measured records/timing/error/commit windows are never replaced. Twenty
readers, full corpus, at least6000samples/class (Root's10000declaration retained),
exact10s/150new-progress/75CAS minima, caps/defaultHTTP200/100ms targets and1.25ratio
remain unchanged. Any actual generation/cohort change causes the normal miss;
there is no pinning, injected cache or synthetic warm start. The assessment also
requires zero native/CAS commits in the declared warmup interval and verifies the
separate HTTP driver's source-denial/cgroup/provenance boundaries.

Focused warm-profile run1 retains58passes/1failure in59.35s: the new four-reader
service test omitted the documented four control slots and observed36read refusals.
The owned test now reserves those same four slots as the diagnostic profile and
retains its actual result JSON before assertions. Run2 uses a new basetemp; all
prior evidence remains. Initial Ruff reports assessment complexity/one long line,
then the new test's literal exception style; both are corrected without ignores.
Focused real SQLite/IPC/HTTP, types, docs and fresh full comparisons still need
actual passing results before DBJ009 acceptance. DBJ010 remains unread.

Focused warm-profile run2 passes59tests in60.23s. Independent review then finds
that completed warmup evidence could be lost if a producer fails immediately
before measurement; Root checkpoints completed warmup before entering either
service or HTTP native windows. A regression injects that entry failure and
retains actual warmup counts/errors. Seven rejection cases independently exercise
the warmup driver's denial, PID, cgroup, resource, write-overlap and abort facts.
Final focused run3 uses the exact command
`rtk proxy uv run --locked --extra server --extra mcp pytest tests/unit/test_indexed_benchmark.py tests/unit/test_indexed_authority_pressure.py --basetemp=.scratch/d9warm3 -q`
and passes67tests in67.15s (`root-warm-profile-tests-3.log`). Current full Pyrefly
reports0errors/30suppressions/80warnings (`root-warm-profile-types-2.log`);
Ruff check/format, documentation alignment223human/35helpers and browser contract
export checks pass. The earlier closure-capture Ruff finding is fixed with bound
phase/workload defaults; no ignore or acceptance target is added.

Independent contract audit SHA
`faef05281c8d99552fbea23415a005652008e6ceec6d003ebc343df0a49f621b`
and protocol review SHA
`116a79bc86fb4f0419b7dce57539dd7bd842c7a979e2a93b3986451ae954a80d`
confirm finite declared warmup is permitted and measured samples/errors/timings/
write minima remain unchanged. The second review's evidence-checkpoint finding
and closure are retained, not erased. These reviews do not replace full runs.

Fresh baseline4 now runs alone under4CPU/8GiB with10,000repositories/34files,
20readers,1000samples/class and20warmups in
`.scratch/dbj-009-benchmark-baseline-4`. All1,234non-agent inputs are frozen:
source-set SHA `003a74f5d78f06e7de9327e868c875ae3043b7cba6401752a86ce4e318563512`,
manifest SHA `ec0c87de3e32116dbaf1a13a09ebe0920028c83f084873104e1e6fe7fef4526e`.
Separate pressure4 retains the declared10,000samples/class and original targets;
it and the strict gate remain unperformed. No source/human-document edits or
concurrent heavy checks run during this freeze. DBJ009 remains unaccepted.

Independent follow-up finds two negative-reporting defects after that initial
checkpoint repair: partial named classes can raise KeyError in metric/metadata,
outage or scale assessment, and missing default-mode classes can be omitted from
the pass calculation. Receipt SHA
`e3547e642845e8b4e9a293dcb69c8bbda28507d1178419109e40f64452373440`
preserves those findings. Root stops baseline4 during owned seeding before editing
its benchmark:819,200statements, SIGTERM to its sole transient unit, runtime1m59.153s,
CPU1m41.325s/530.4MiB peak. There is no native producer or measured result and the
partial run is not accepted; interruption receipt SHA
`232288a63ce67eba8bc6bf9f48808a67c72b5e01de08c5942e80971d49bc435f`.
Source freeze4 ends explicitly. Its partial database/log/source archive remain.

An initial eight-case regression reproduces eight KeyErrors in2.29s
(`root-warm-profile-incomplete-regression-before.log`). Root then assesses all four
expected classes at both boundaries/phases, marks absent/incomplete evidence as
failed, guards ratio/scale evaluation with explicit completeness and keeps actual
warmup diagnostics. Forty cases span both boundaries/phases with/without a fatal
error and warmup-only, missing, missing health/importer and missing timing records.
Those and eight adjacent checks pass48/1.71s
(`root-warm-profile-incomplete-regression-after.log`). Additional Ruff findings
were statement-count/assertion style only and corrected without ignores. Final
current-tree focused tests/types and independent re-review precede fresh runs5.
No measured target, sample count, error count, source guard or write minimum changes.

Human documentation review7 passes with no findings; receipt SHA
`c9f42a21ac410138679c6d637b5ca764bf6b907de7684964d6f8516fc36f2166`.
Only ADR167 and performance guidance differ from review6; seven other pages are
exact. All120historical anchors/122current anchors,569local references,30shell
syntax checks and one TOML parse pass. Three external links remain unverified.
The strict-gate runner/tool/cache preflight finds no missing prerequisite and
about19.7GiB free space. Old gate8's exact backend temporary footprint is unknown;
new gate9 retains two distinct owned runtimes. Actual full runs/gate remain required.

Current focused run5 passes107tests in63.84s using
`rtk proxy uv run --locked --extra server --extra mcp pytest tests/unit/test_indexed_benchmark.py tests/unit/test_indexed_authority_pressure.py --basetemp=.scratch/d9warm5 -q`
(`root-warm-profile-tests-5.log`). Full Pyrefly again reports0errors/30suppressions/
80warnings (`root-warm-profile-types-3.log`); Ruff check/format and diff whitespace
pass. Independent assessment re-review closes all three findings, PASS receipt SHA
`436f053893d93d33b0226524e6c72225c51c7e2f5c1f90099a0a9e2952e254d2`.

Fresh baseline5 now starts alone under the unchanged4CPU/8GiB/CPU0–3 budget and
10,000repositories/34files/20readers/1000samples/20warmups. Its1,234frozen non-agent
inputs have source-set SHA
`7c4e79ce3aa0bd9eacf3f90784d3b2c7a83cdc718abdb4a742e0395996a791b3`,
manifest SHA `20b89a60064dfee1a09b2ce146a864c088dbf593483f099c6b91b1f0072a07b2`,
archive SHA `9470de3261aa3a750e137a5a829e22582cc9e77069b6a5e3cfd4078ed51d9a64`.
No source/human edits or other heavy checks run during this freeze. Separate
pressure5 still requires10,000samples/class and all unchanged targets/minima;
strict gate follows passing comparisons. DBJ009 remains unaccepted/DBJ010 unread.

The final static adversarial review resolves233distinct prior test references and
binds45current source pins to freeze5, with no additional uncovered fault defect
or unsupported acceptance claim. Immutable review SHA
`4812dd6575b3bbffb42eac7b46e8eee39cf177d53de63fc8ae59e50681d0c8da`
and current-evidence addendum SHA
`6d3e28d1ebbb5209c43c1e77be830a1e9250e6fc145b7b8d1e87cd92ca69fe8f`
cover actual process/report/filesystem cuts, FULL/BUSY/queue/WAL, authentication/
secret fences, frozen intent, missing/skewed restore, the actual accepted008wheel
client/timer/downgrade holds and fourteen read-only MCP tools. Both required gaps
remain explicit: current full matched performance matrices and unchanged strict
web/build/functional reruns. The focused qualification receipt SHA
`ddc27beb06440a56802b365632e35e5986f49585205861454924c0ed9b523ec1`
pins all failed/current tests, reviews, human checks and interruption provenance.

Baseline5 completes with exit1/full-scale shape/zero measured errors. Its only
failed check is HTTP source-blocked files p95=100.180360ms against100ms; healthy
files p95=99.801533ms. HTTP healthy/source-blocked p95ms are Library109.303/120.541,
technical134.863/124.594 and detail85.486/89.120. All source-denial, other latency,
outage-ratio, count/concurrency/default/resource checks pass. Result SHA
`1d1bf1f8ebed982f6d725dc92ced8735924b40494f1e7cade3ef55cebff4befb`.
This small excess is still a failure; no rounding, target relaxation or relabeling
is used. All1,234inputs remain exact before the separate pressure5 launch, which
retains10,000samples/class and provides current native-write diagnosis. This pair
cannot establish accepted performance while baseline5 fails. Independent read-only
review examines concrete hot-path overhead without approving additional source.

Pressure5's eight service classes all complete10,000actual reads with zero errors.
Healthy Library/technical windows record315/342new progress and296/340CAS; outage
records303/348progress and300/348CAS. Detail/files healthy record61/62progress and
112/117CAS; outage61/60progress and112/120CAS. Thus all four small-page native
minima fail, despite26.7–30.5s overlap. Independent inspection confirms continuing
commits near the last read (0.005–0.184s gap), rather than capped/idle producers.
Pressure5 remains running for HTTP diagnosis, not accepted performance.

A global30,000sample count would project1,020–1,044technical Saves and exceed the
unchanged1,000cap. Independent contract review confirms fixed per-workload sample
counts are permitted: each class needs its declared count and minimum6000, matched
across healthy/outage and both boundaries. Root plans optional predeclared CLI
overrides with `--samples` as the preserved fallback, a resolved recorded map,
strict unknown/duplicate/range/pressure-floor validation before seeding and exact
per-class measured/timing counts. No adaptive extension, discarded errors, changed
reader/rate/cap/target/default or capped-writer idle-tail qualification is allowed.
Provisional service geometry is10,000Library/technical and30,000detail/files; it
cannot be final until actual HTTP pressure and the copy-candidate results exist.

Root authorizes isolated preparation of only the benchmark and its unit tests in
a fresh detached owned worktree, based on exact freeze5 source bytes, while Root
retains sole PRIMARY ownership. No new test/profiling/dependency synchronization
runs during the current full pressure. The two-line exact-mappingproxy thaw
candidate is separately prepared/independently reviewed in ignored artifacts and
unexecuted. Contracts/human guidance and required invariant/ADR review accompany
any qualified PRIMARY import after pressure5 drains. All failed attempts remain.

Pressure5 completes normally with exit1/full-scale shape and160,000measured
attempts/zero read errors. Both actual native lifecycles drain, exit0, reconcile
byte proofs, frozen intent and truthful partial outcomes without errors. All
1,234inputs remain exact through both runs; end-manifest SHA
`58456899c4ac8f0b52b3f28b2663c51a8ee979e4dceee197ae7b84f0a30850fc`.
Result SHA `db2b4c0b8f293497517cb26d3de981ac230d266b24e1174d4e510a0aad2e2e3e`;
completed summary SHA
`f000909ce40e9c755d9e39d50f5eca9a703eb8ec627a1c1846aa6377adf3d1f3`.
Eight checks fail: the four service detail/files native minima above, and HTTP
healthy/outage detail p95=136.658/138.277ms and files149.652/150.484ms against100ms.
HTTP Library157.197/163.929ms and technical185.082/182.358ms pass200ms. All other
measured/source/default/warmup/count/lifecycle/resource checks pass. Every failure
remains failed; Source freeze5 now ends explicitly after actual full completion.

Actual HTTP detail10,000reads record259/241progress and328/331CAS, and files260/255
progress and355/364CAS. Consequently the provisional30,000file count would exceed
the unchanged1,000CAS ceiling at the observed HTTP rate. No such map is launched
or accepted. Final fixed geometry must fit both boundaries after the concrete
runtime repair, or explicitly declare separately reviewed boundary counts while
preserving all per-boundary minima and healthy/outage comparability.

Static inspection identifies a concrete contention hypothesis: the same credential
registry RLock protects metadata capture/current checks and is held by native
nonsecret commit guards across BEGIN/DML/COMMIT. Root authorizes only a bounded
owned profiling proposal to measure exact wait/CPU/hold and metadata queue times;
no credential guard or lock change is yet implemented. Any repair must retain the
full registration barrier through COMMIT, correct reentrancy/lock order, current
visibility fences and relevant INV002/024/025/ADR review before Source changes.
The separately sealed two-line copying candidate now runs its bounded fresh-fixture
functional/rendering comparison after pressure5 is inactive/dead with MainPID0.
This is not full-size latency acceptance. DBJ009/010 acceptance remains pending.

The bounded copy candidate passes functional, wire, nested-copy, byte/refusal,
adversarial metaclass and provenance checks against the same fresh25-file page.
All five alternating pairs improve; median per3000data renders251.659→150.527ms
and fresh-context envelopes312.536→212.052ms, about33.5–33.7microseconds saved per
render. Profiles preserve72,400recursive calls/15,600mappingproxy.items calls,
reducing generic ABC checks15,800→200. Result SHA
`fba2501b810ddb3b885cf757f0fd410ec90d14b4b0e085df747858b014f2c9ba`;
independent interpretation SHA
`bf3b525df2cca9a2772a5b8aac4a0f4c67d09eccdd41442f832ae99e2eae1d19`.
This supports the exact two-line copy optimization, not a claim to solve native
HTTP latency, cold misses or lock contention. PRIMARY import remains pending.

The isolated fixed-count package qualifies against final helper/test bytes:
143tests pass74.96s, prior143pass81.59s retained; full private src/tests types
report0errors/30suppressions/80warnings and direct helper types0; full Ruff and
format checks pass. All1,232unowned Source pins remain exact before/after and all
26actual native socket descriptors are83UTF8bytes. The private interpreter is
Python3.14.6 with its own locked editable environment. Initial ignored-worktree
type-selection, direct-helper annotation and lint failures remain recorded.
Validated packet SHA
`05679c9a0fa497aee1c7ad3b02a370a108fb565265a2ebd4af592ed6a37fc0da`,
exact two-file patch SHA
`7cda7925740c6de8e324eab7d84f1327af05be7029f67eefc4fc5f204cf99bea`.
No final count map or PRIMARY import is selected. Actual HTTP results invalidate
the earlier provisional30,000file count; unchanged caps remain abort conditions.

Root and independent reviewers prepare the bounded contention diagnostic against
unchanged Source. Proposal SHA
`09fe0366ffd7915f64b94349e1b1af84b18985a223e3129abb354ca6e076db53`
pins27relevant files; the runner checks all1,234freeze5inputs as well. Actual
metadata queue/worker wall and thread CPU, original registry-lock wait/outer hold
intervals and native report/Save/writer CPU are instrumented without changing
application lock semantics. A first-window tail may produce300actual reports for
full-prefix conditioning outside measured intervals; no ninth window, cap lift,
SQL history injection or rate change is allowed. Independent prelaunch corrections
preserve completed drivers on tail failure, make hold-end timestamps conservative,
bound overlap analysis and omit exception values from diagnostic failures. This
is a tiny perturbed diagnostic; it cannot replace full-size acceptance. No lock
repair is approved before measured contention and contract/invariant/ADR review.

The first actual contention diagnostic launches only after exact independent
review/1,234input checks under4CPU/8GiB/CPU0–3. Runner SHA
`4f936a4d8a3d2f63ffc2a2fd626669515a72eeaf080201482a2e38c2bbb18dc2`,
static review SHA
`d3d365f21f9c2fd45f8b3b56a441e9f495985580b4663b685a6b21754aa67240`,
launch receipt SHA
`3444f31bac83a9936dcda83b14163361dbcddc4e8e280f1faa43359f3aa41a9e`.
It exits1 before usable attribution: pstats cannot construct an empty profile
during postprocessing, masking an earlier unpersisted fatal. Original runner,
checkpoint/profile files and log remain; the original fatal cannot be recovered
truthfully. A separate stdlib-only two-thread probe shows Python3.14.6 rejects
simultaneously enabled cProfile sessions with ValueError. That probe establishes
a diagnostic-tool limitation, not the exact missing original exception.

Root's earlier report of a nonexistent logging API referred to a pre-seal draft;
the actual launched runner already used the correct `current_correlation` call.
The user-facing correction and failed attempt remain recorded. No application
source changes and no contention result are claimed. Attempt2 is authorized with
no active cProfile: exact per-request queue/worker wall/threadCPU, registry wait/
outer hold overlap and actor timing retain original concurrency. Raw state must
be checkpointed before postprocessing, and the same source, resource, source-denial,
native/cap/warmup/conditioning and normal-drain guards remain mandatory.

Direct diagnostic attempt2 completes exit0/valid with8,000measured and160warm
requests matched,617native progress/586CAS, no errors/refusals/live owned threads,
actual byte/frozen-intent proofs and normal producer0 closure. All1,234Source and
27selected pins remain exact. Result SHA
`5642085b4f68bbdc66c0e3b05e511be490b5f276b7de1e10c13689f0f3616051`.
Healthy detail metadata queue p95=114.832ms, worker wall53.154ms versus CPU4.399ms;
registry acquisition37.359ms and conservative actual writer-hold overlap29.930ms.
Outage detail equivalents are114.097/49.531/4.446/31.531/25.023ms. These are
separate distributions, never added/subtracted as if the same tail requests;
the bounded perturbed diagnostic establishes substantial blocking, not complete
full-size latency, fsync or GIL attribution. Its first existing-window tail produces
254additional real reports outside measured reads to reach300before normal pause.

Measured blocking satisfies the prospective security review's adoption condition
(review SHA `9164bd54e88d449b73cd2e70aedc0e3f74dd85cce8b83a17c3536fa97cec33ae`).
Root reviews technical-record policy, INV002/024/025, ADR index and167/168, and
allocates unused decision169 before Source implementation. The new decision keeps
registration stable through actualCOMMIT while short immutable snapshot reads use
the unchanged data-lock/set identities. All callback-bearing paths acquire the
reentrant stability barrier before data; exact built-ins use callback-free short
reads, generic paths preserve original behavior. No lock-free/GIL assumption,
credential policy, cache, dependency, host authority or SQL deadline changes.
Root amends ADR167/168, invariant enforcement and human fixed-count guidance in
the same package. Both qualified benchmark and copy packages remain unimported
until current-source diagnostic completion; now Source implementation may proceed.

The registry implementation qualifies privately with two expected RED failures
in6.34s on old runtime,15focused GREEN passes4.33s and990affected passes130.00s.
Explicit580file types report0errors/30suppressions/80warnings; Ruff, formatting and
224human/35helper alignment pass. Exact five-file package manifest SHA
`2ab711ec1e6da901ba4918d1f5cb409d010f2ab5c11edc41e9e273d66d62ed26`,
tar SHA `8ba545bf0c26d57c641d1d093ff3f40d45dd8992d4526f323f192ac1ed060058`,
independent final review SHA
`c456582bec780caa8d7957f4e38a19d0a2509e38aec5119179f10bef47f03d82`.
ReadVisibility's entire class, canonical sanitize/is_sanitized_json and post-capture
redact_text behavior remain AST-identical; other guard changes are lock scopes.
Root imports exactly2runtime/3test files after byte/mode review; import receipt SHA
`1824c387eabc19e2cc75bef4231931d927e685b5918937ac0bba94f7dac0d0eb`.
The qualified count/copy import receipt is
`d2a47778e8545f582b26eb9af841d846cbf770a09071d42cc796c8d66fd1d687`.

Root combined integration1 retains964passes/14failures162.71s. Two small owned
pressure tests finish before their required real write counts; increase declared
unit samples400→1200 and100→1000 without relaxing3/positive commit assertions.
Twelve CLI/logging cases were incorrectly grouped after daemon API tests in this
manual invocation and correctly refuse startup reconfiguration; repeat places
CLI checks before daemon checks, matching their supported process boundaries.
No production logging control is changed. Root full type checking also finds
the exact mappingproxy branch needs explicit static narrowing; an existing
`cast` provides it without changing the returned object or copying behavior.
Current types pass0errors/30suppressions/80warnings. Ruff/format, docs224/35 and
browser export pass; these internal helper changes do not alter audited wire IR.

Combined integration2 retains977passes/1failure169.56s. All read/write overlap
assertions now pass; the remaining failure is Root's stale100-sample expected
literal after declaring1000. Root corrects that expectation and runs current
pressure/rendering/body-encoding checks on a fresh owned runtime. This is not a
product failure, but the failed attempt remains recorded. Full-size comparisons,
Root final strict gate and DBJ010 remain required before Stage2 acceptance.

Root's corrected pressure/rendering/body-encoding run3 now passes66tests59.45s
(`root-registry-correction-3.log`, fresh `.scratch/d9registry3`). The preceding
combined run's other977passes remain valid against the same runtime source; only
the stale expected-count literal changed afterward. All actual progress/CAS overlap
checks pass. Full types remain0errors/30suppressions/80warnings, full Ruff0 and
1231formatted files, alignment224human/35helpers and browser contract export pass.
No audited wire IR/DTO changes arise from this internal registry/copying repair.
Final repository gate still tests the complete current tree rather than relying
on these focused results. Runtime slots are released for a short normal sizing
diagnostic and then the required fresh full-size comparisons.

The direct diagnostic's final independent result review is SHA
`25d088cfc01d169d7a2279b45820b77de638d4f95cd7b37bd1c8785254d81c05`;
summary SHA `89a1d3a37f185fd8657c3f62c23eb8d1bce8f761f73b7578e3799cc1546bc9b7`.
All8,160request overlap fields and paired client-tail summaries independently
recompute exactly. Its raw timing brackets have microsecond-level differences
(maximum6.2microseconds), not a new millisecond attribution. The first measured
Library interval contains26commits;46whole-window commits precede the explicit
tail and254occur within it. No unmeasured tail writes count toward acceptance.

Human review8 passes11pages,125preserved/132current anchors,894local references,
30shell syntax checks and1TOML parse with no findings. Receipt SHA
`50a9a54edc7ff0f6a8fccc26cc749d8263cb298bf24c4ce6539fa14cb920083e`.
The three pre-existing external links remain unverified. Freeze6 captures all1,236
inputs at source-set SHA
`1e99aafa0e02a7f74530568d10e66a2cfd3030a769a5cff783fc9bf627b67931`,
manifest SHA `73435cea58c89d224bc253b7c17876462944475f84b6d24dff2fc239cf347640`,
archive SHA `e66d1a9d76d70c7baf94d4c5e770390e0b2e204a354de1a997b3bd6ff8b9437d`.

The normal uninstrumented service sizing probe is valid but reveals control
starvation:20actual readers/24SQLslots,8,000zero-error cache hits after300actual
preconditioning reports;2,000reads/class commit only1/1/2/2new progress and6/8/8/6CAS.
Windows last4.6–5.8s while progress whole-report latency is1.6–1.96s. This is not
evidence that a merely longer count will qualify. Independent sizing/geometry
reviews SHA `9a4a66b60ae1c21bedbf2a8b7de6060270bec4bcf295e06a7bfa376195dfb26e` /
`b3f81ec5404a1d4d862cead486cee1eeb17e9481c59604003b7653bec695d3ad`
verify source, tripwire, writes, bytes, immutable intent and normal drain. No common
pressure6count map is justified by this tiny probe; it is not formal infeasibility.

A separate normal tiny HTTP probe finishes8,000reads/zero errors and valid source/
drain proofs; result SHA
`dac66e1d97c4b830dae0962446ee127e0e721ce29f15d57fd8381601699c5e14`.
HTTP healthy/outage detail p95=103.269/107.462ms and files116.762/115.724ms still
exceed100ms. Library111.119/118.590ms and technical116.842/118.581ms meet200ms.
Only6–7progress/13–14CAS commits occur per1,000read class. This is diagnostic,
not a passing full-size matrix or an unchanged-run comparison with instrumentation.

Root authorizes two bounded investigations without product Source changes. One
private proposal studies byte-preserving transient native event-page transfer to
reduce repeated SQLite/Python handoffs; it must preserve original100row pages,
UTF8/type/error behavior, logical row/byte charges, deadline, raw fallback and full
fresh validation. Design audit SHA
`5a4f0a60d0657f2c9592fc091e3b15c1fce50dcbd7ec439653f5702e65c94e03`
rejects a naive JSON aggregation drop-in. No validation cache, schema, cap, worker
DB access or Source implementation is approved by that audit.

The other is an ignored in-memory load-driver experiment: zero-duration cooperative
yield only between completed attempts that have a next attempt, outside per-call
timing but within the measured interval. Contract audit SHA
`75cb5ef9dfbfe1750282e7094fc334b5352f9fcc5176287736a2909aaeb2347c`
permits an explicitly declared new profile because no fixed readQPS is specified;
it is not offered-load-neutral and cannot silently replace the failed saturation
runs. Root records actual yield wall time/QPS/active-read coverage/write overlap.
No adoption, positive pacing, terminal idle interval, target/cap/rate relaxation or
new acceptance claim follows. The original1,236Source inputs remain frozen.

The ignored cooperative-yield experiment completes normally with zero errors and
unchanged1,236Source inputs, but produces2/2/1/1progress and7/7/8/8CAS per2,000read
class, compared with unpaced1/1/2/2progress. Actual read-active coverage is99.998–100%,
average active logical calls18.79–19.31of20, offered rate332–415attempts/s and
observed yield roughly0.9–1.0ms per call. Result SHA
`22500ace0898e2838dea0c21897688c6ac28155b00f27948061dc355e6d9b67c`.
Root rejects adoption: no meaningful progress improvement, no changed benchmark
policy or product scheduler is implemented. The negative experiment is retained.

The private transfer lane now has a concrete conditional design: preserve original
100row SQL page and snapshot, qualify UTF8 at normal reader configuration before
the final authorizer, carry raw text bytes as bounded ASCII hex with sequence/type
metadata, decode strictly inside the original lease/deadline and retain original
row-query fallback for unsupported encoding/types/size/budget conditions. Every
statement and logical row/byte charge remains visible; carrier allocation/work is
bounded and separately recorded. No rawbody normalization, durable format, cache,
worker DB access, cap or global scheduling change is authorized. Functional
counterexamples precede a private paired normal-load probe and any Source adoption.
Baseline6/pressure6 and strict gate remain not_run with those concrete prerequisites.

The private retained-page transfer functional package passes228affected cases and
40final transfer cases, full581file types0errors/30suppressions/80warnings, Ruff and
format checks. Counterexamples include invalidUTF8 with original failure class and
prior row accounting, earlier budget refusal, NULL/BLOB/REAL raw fallback, carrier
expansion/tight limits, UTF16 provenance/raw fallback and backup reader cleanup.
The original query remains the counted fallback for packed native SQL failures;
failed readers retire. All decode/accounting/deadline work stays within the lease.
Original raw query, settings/authorizers/writer/schema/parser AST remains unchanged;
the retained loop differs only at the private transfer call. The equality proof
normalizes that single call for comparison; it does not claim no actual call change.

Frozen private manifest SHA
`f8261a9908110d32130958b8ffb378c73bb9748b0387cc4d3c8211cab27132eb`,
tar SHA `5dd1f72da0fd4bd9e5737c2d9c0955964d06812e4d2790b5f17666ed4e9ddc9f`,
independent exact review SHA
`d0854fec7731d3f76a77ed457cba2869c14336533294514a85781257df1ddea9`.
Only two runtime files and one new test differ in the private worktree; PRIMARY
remains freeze6. Memory witness preserves identical logical rows/body bytes but
records roughly5×transient Python heap on padded large pages (4.1MiB raw page:
4.15MB raw versus20.56MB packed peak). Carrier/value ceilings remain unchanged;
this is not native RSS or performance acceptance and not a new durable format.

Root authorizes exactly two alternating normal-load pairs, O1→C1→C2→O2, only after
exact runner review. Each uses fresh8repo/34file data,4CPU/8GiB/CPU0–3,300ordinary
preconditioning commits outside reads,20actual readers/24SQLslots/control4,
2,000reads per healthy class/20warmups and unchanged native20/CAS10/caps. No
profiling, lock proxy, pacing/yield, cache or validation omission is permitted.
A light candidate-only counter hook proves packed-path activation and records
logical/carrier/fallback work; its overhead is explicit. Source, module, scope,
denial, byte/frozen-intent and real-drain proofs remain required. No Source import
or full-size acceptance is authorized by functional success alone.

## Completion evidence

None. Before marking completed, record the final relevant source/tree identity,
acceptance outcomes, exact unit/integration/functional/gate commands, human-document
dispositions, remaining separately authorized operator actions and commit or explicit
uncommitted-delivery state. Update the existing selector/progress handoff as required
without duplicating task status into a second tracker.

Controlled retained-transfer comparison launched2026-11-13 after exact runner
preflight and independent static review: runner SHA
`3fe90b7201fac69ee212e133159a7f8fa9588cecc00e857bf412c9bd8c9e48fe`,
candidate counter hook SHA
`5e60f4b0534175ea00d1670eab0be70c159920800a361dd0e6a64f20f2d1c641`,
peer review SHA
`e1f08e584bc1399731a56bb05c8e14760d7665bf01ec2ce408e0213be0ed908c`.
All1236 PRIMARY inputs remain frozen1e99; private candidate remains84f3.
Four sequential fresh8-repository/34-file arms use original1→candidate1→
candidate2→original2 under the same4CPU/8GiB budget. Each preconditions300
ordinary actual progress events outside measured reads, then executes the
unchanged four healthy service classes at2000reads/class,20readers and20warmups
with original20Hz native/10Hz CAS activity, deadlines, caps and control reserve.
No yield, pacing, profiler or GIL policy change is present. Candidate-only
transfer accounting adds overhead and must remain explicit in interpretation.
First command is recorded in
`.scratch/dbj-009/retained-transfer-pairs-1/original1-launch-1.json`; unit
`hfcache-dbj009-retained-pairs-20261113-o1`, session96663. No result, Source
adoption, full-scale performance or Stage2 acceptance is claimed at launch.

Completed exact four-arm comparison; Root rejects PRIMARY retained-transfer adoption.
Independent Root result review is
`.scratch/dbj-009/retained-transfer-pairs-1/root-result-review-1.json`, SHA
`4b5fb982a6e60601d86729d6a818cabc9e81fd27b6189422a06ec5ec9f4e5df8`.
All32,000 actual reads complete with zero read errors. Original1 remains invalid
from one actual technical importer `HFAPI005`; candidate1/candidate2/original2
pass all diagnostic guards and every owner drains normally. Native progress
counts per2000-read Library/technical/detail/files window are original1=2/2/3/1,
candidate1=3/2/2/2, candidate2=4/3/2/2 and original2=3/1/2/1. Candidate packing
activates for663/666pages with no raw fallback or packing failure, but progress
still stalls and read p95 gains do not repeat; detail/files regress in both
pairings. Candidate-only counter overhead is retained and quantified. No
full-scale acceptance, Source adoption, threshold/rate/pool/deadline relaxation
or replacement of the invalid arm is claimed. Preserve private functional/
heap-cost/evidence package and all four raw results. Next bounded diagnosis
will attribute an actual current-code controller report before another repair.

One bounded whole-report phase diagnostic launched after retained-transfer
rejection: `.scratch/dbj-009/report-phase-diagnostic-1/launch-1.json`, unit
`hfcache-dbj009-report-phase-20261113-a1`, session58735. Runner SHA
`7f52226cb91103a0105e2e2ea91ffcc67527e7c549e2d3dc532618516ad4bc6b`,
hook SHA `a9ef8c456a9e817e9cd30f768e9375a5dfd2edd82739c29cd505b7f508572382`,
independent review SHA
`adfe5cbf3c1e6b9af3977fca68f4c854a7c6b98f15e29943e2d332a9f8386d1a`.
It forwards actual original functions/context managers with a selected report
thread token and writer-guard handoff; zero profiler objects, no copied SQL,
connection/lock proxy, GIL/pacing change or Source mutation. Select exactly one
real progress report after preconditioning with at least10 sampled actual
measured reader calls active, then independently verify overlap from retained
request records. Preserve all read/native/importer outcomes and normal drain.
Phase wall times include observer overhead and native/interpreter/scheduler
waiting. Query iteration/accounting and pre-guard residuals stay explicit; writer
phases overlap Future waiting and cannot be added as independent costs. No
result or unique kernel/GIL/fsync cause is claimed at launch.

The single-report phase diagnostic completes with all guards passing and normal
drain. Raw result SHA
`94877c819391ec000dfe78b373f82e0600fbf2d9e6e3a293338004cbfd316aee`;
Root independent phase review SHA `bc015f15a0d04c22ea0ad435b38c46bde6653a6db5e1faec9f7a7da271079c4f`.
The selected actual report overlaps20 measured read calls, takes1112.192ms
wall/31.488ms controller-thread CPU, with903.654ms in two Future waits. Eleven
snapshot entries total84.704ms, including71.192ms file validation;15controller
read queries total68.134ms and256parser calls21.292ms. The main writer guard
body is703.999ms, with dominant statement spans436.920/99.570/129.013ms; peer
registration guard is82.660ms. Writer work overlaps Future wait and cannot be
added to it. Source-derived SQL map verifies all seven original statement
hashes; expanded `_USAGE` contains37scalar SELECTs. No callback counts,
query-plan diagnosis or unique GIL/kernel/fsync cause is claimed by this trace.
Broad snapshot grouping is deprioritized because it addresses a secondary cost.
A separate count-only callback diagnostic remains pending. A tiny owned
in-memory semantic probe proves repeated authorizer toggles repeat DML
authorization while one stable strict callback reuses approved statements;
uncached fixed owner scripts with explicit autocommit refuse submitted
transaction commands, preserve rollback and reject cached checkpoint bypass.
Semantic receipt SHA
`e64734baf5f5fb741a0100105ca35e2432d43c0e8b9332ee08185c07d84422ab`.
This is not actual report performance or PRIMARY adoption. A bounded private
writer-authorizer candidate is preparing after primary-source safety review;
all original file/credential/deadline/COMMIT and transaction-owner constraints
remain mandatory, including tests that cut the actual new COMMIT boundary.

The separate actual callback-count run completes all four measured classes with
all diagnostic guards passing. Exact command is retained in
`.scratch/dbj-009/report-callback-diagnostic-1/launch-1.json`; unit
`hfcache-dbj009-report-callback-20261113-a1`, session51232. Peer review SHA
`48c325226cf2ec2d1ee05254b4cb1ea414d0269af693e2e7d1af6637e9ad42ce`;
raw result SHA `38de8819e17de752bdcca77e2c78cadcfa7365fbba85258b8b4ea57e0fdebbb6`;
Root independent callback review SHA `740b38fed7768b61e302906b0058a01ccad8458c2ea82aefea7d4214118ad718`.
The selected actual report takes852.825ms and observes1349original writer
authorization callbacks versus7original deadline callbacks. The module-local
clock alias identifies the exact unchanged deadline lambda; return values,
1000-VM polling, deadlines and all SQL remain unchanged. Callback internal time
excludes native/GIL-entry wait; no unique cause or candidate benefit is claimed.
This evidence prioritizes the private stable-authorizer candidate over relaxed
polling or broader read grouping. Formal fullscale and strictgate acceptance
remain pending; PRIMARY Source stays frozen1e99.

Private stable-writer authorization qualification (not PRIMARY adoption) first
passes24targeted tests/1.41s and262affected tests/186.15s on runtime SHA
`c7dc0f56b0a8bf1c166afeaa6b7bc1c8d5924f9f38b3495cbf2659d10ec2daf8`.
Actual COMMIT/privacy/process cuts move to the native executescript boundary,
with original application-phase arming preserved. Targeted attempt1 retains
20passes/two test mistakes; initial types retain five test-only errors and lint
one test-style issue. Corrected explicit581module typing passes0errors/30suppressed/
80warnings/14.27s, with1,013,114analyzed lines and own private interpreter/ignore
override, not an ignored-checkout empty success. Raw attempts remain under
`.scratch/dbj-009/writer-authorization-prototype-1/`.
Root review then identifies one additional private integrity gap: losing the
expected authorization observation after actual application COMMIT must stop
the owner, rather than merely fail the current unit and continue. Add a
post-qualification selective-COMMIT-cache native regression RED against this
version, then a fatal owner-close/drain repair GREEN. Reopening must distinguish
the committed-but-unacknowledged affected unit from queued DML that never ran.
Final applicable checks and source package are pending this repair; prior
passes remain bound to their actual runtime hash. A normal four-arm successor
runner is preparing but cannot launch before the final qualified package,
independent review and runtime release. PRIMARY remains frozen1e99.

Final private stable-writer authorization package qualifies on runtime
`36a9db10aafd7f6433f2b1b3b680d14c85d9f5831a4e294c74268080b53f3432`:
27targeted integrity/ownership tests pass,265affected tests pass/182.18s,
explicit581module types pass0errors/30suppressed/80warnings/13.65s with every
expected input present in debug and247,972project lines. Ruff/format/diff and
independent final review pass. Qualification receipt
`.scratch/dbj-009/writer-authorization-prototype-1/qualification-final-1.json`
SHA `72125574f6238d862b9c425b1a2297e0f9574f360787c65fda1760894c05ede9`.
Prior cached-COMMIT RED1failure/5.49s and checkpoint callback RED2failures/10.50s
remain with exact pre-fix hashes. GREEN proves affected unacknowledged COMMIT
persists, queued DML never runs, and callback failure stops the owner immediately
even with no later request. Final candidate1237file source-set93d91ed; parent
all1236inputs remain exact1e99. Six-file package SHA
`41fa34cc77ad4bcfc70b29ab5019d2b284d4b9ebc53261cc9bf4dcb406533c2a`,
manifest SHA
`7d9fbae01c53d3f5fd5815d5b2aadec362432b4639268a52742fbdc45c651b98`;
Root exact tar/modes/live-file/runtime/fixture review SHA
`1de519789760c1bc6ccaa60e2e1e1300e0e36b37c091e4b411759cb135654928`.
ReadSnapshot, read authorizers/pool, original unit SQL policy, backup, migrations,
file checks, submit/close, schema/public wire remain unchanged. Runtime is
released after both test/type sessions exit0 and private process scan is empty.
Normal fresh original→candidate→candidate→original performance is next; no
PRIMARY adoption, formal performance, strictgate or Stage2 acceptance is claimed.

Normal writer-authorizer performance comparison launches after exact final
qualification/release/review: runner SHA
`19ed5bb7dfdaf4ae126b4f2a59f04b3648357410cb20d2f47bf7bb6cc704042b`,
startup-only activation hook SHA
`ae0e948fbb00f4eed00e2158cb66955647699688ed2929fb57e9985057647229`,
peer review SHA
`adbf5183642e45663e9566c49c25e27accb0d9c90089df907a21f40d6f780414`.
Use fresh original1→candidate1→candidate2→original2 under the exact prior normal
8repository/34file/300precondition/2000readsperclass/20reader/20warmup geometry,
4CPU/8GiB, native20Hz/CAS10Hz, original caps and24SQLslots/control4.
No profiler/phase/pacing/lock-proxy/GIL changes. Candidate-only activation
forwards startup qualification and adds one append/lock per startup; it changes
no measured DML. Guard requires a successful actual pressure-owner qualification
after fixture creation, preventing thread-ID reuse from crediting a prior owner.
First command is saved in
`.scratch/dbj-009/writer-authorization-pairs-1/original1-launch-1.json`; unit
`hfcache-dbj009-writer-auth-pairs-20261113-o1`, session39977. PRIMARY1e99 and
private93d9 remain exact. Results and any new failures are pending; no PRIMARY
adoption or formal acceptance is claimed at launch.

All four normal writer-authorizer comparison arms pass every diagnostic guard,
all32,000reads complete without errors and all owners/children drain normally.
Summary SHA `c6563593ad7a1bb88f58ce5ce375ca75aefefbe353e425b2ae98ab743c43ac81`;
Root independent result/rate review SHA
`a706e4d832e79f5b7c1813c4b7e893e85da5a3d1b05dce4cb66d2d79dcfd7f49`.
Original measured native progress13/CAS61 over42.080s versus candidate38/135
over43.123s; raw counts improve2.92x/2.21x, with normalized native throughput
0.309/s→0.881/s and CAS1.450/s→3.131/s. Candidate improves both write counts in
every matched workload. Service read p95 is mixed; sparse writer quantiles are
descriptive only. This is useful repeated write-side benefit, not HTTP/fullscale
acceptance. One actual candidate HTTP sizing run is authorized next, matching
the prior normal production8SQL/4metadata/20reader/1000readperclass geometry and
first existing-window post-read tail300 outside measurements. No pacing,
profiler, Source mutation, rate/cap/deadline relaxation or retry-until-green.
Root keeps1e99 fixed until that run ends. A reviewed eight-page human contract
proposal remains ignored/Proposed; no Source adoption or Stage2 acceptance yet.

Root adopts the qualified stable writer repair for its repeated write-side
benefit; Stage2/DBJ009 remains unaccepted. Contract-first eight-page amendment
659aff applies before runtime, ADR170 becomes Accepted, then exact six-file
package41fa/runtime36a9 imports with every preimage/mode/hash checked. Root import
receipt SHA `7c8b27047e3837f211db42f09971754ad09c0256b87c53221a4b7010d9d0de0e`.
Current PRIMARY is now1238inputs, source-set
`0b6cea43ef0cb19a0d9598b267332eb882860211556f1e64b5fc2b799106a76b`,
interim manifest `.scratch/dbj-009/after-writer-import-inputs-1.json` SHA
`9a2459b85ab1fa5750a2ed76f411142f240cca1285de0a74f85079052199763c`.
Old1e99 remains preserved history and the isolated count-helper parent, not
current PRIMARY. New source-owned validation/human review/fullscale/gate are
pending. Review8 remains accurate for its older frozen Source only.

The actual candidate HTTP sizing completes8000reads/0errors with all guards and
normal drain, raw SHA
`08afcf9a88e4ad6e11300a7e72260c07230bfb35ad7103f77f076bf96d969b09`,
summary SHA `e77a0efdbf526f11d9af3567811427ab21fd0144cb4dee84993a63aa9d55c6ba`.
Healthy p95 Library/technical/detail/files116.41/117.45/104.72/117.91ms; outage
120.33/115.80/123.71/117.17ms. Every detail/files result still exceeds100ms;
write improvement is not a latency repair or acceptance. Native progress per
1000reads19/13/12/13 and12/13/13/14, CAS25–27; tail300 remains excluded from
measured floors. Next one bounded current-code HTTP phase trace will locate
remaining auth/admission/worker/snapshot/render delay without profiler, lock
proxy, pacing or weakened targets. Root holds interimSource0b6cea while counts
private tests/types finish and then that trace runs.

One current-code actual HTTP request-phase trace launches after exact source and
independent review: runner3528a72c, hook2b73a61e, review SHA
`b6a2899b0d5246d6a2bff0c459bc4c619edabb51a396d1153884fa84e0214274`.
Unit `hfcache-dbj009-http-attribution-20261113-a1`, session4776, exact command
in ignored launch record. Normal1000reads/class,20readers/20warmups,8SQL/4metadata,
4CPU/8GiB and both source phases remain unchanged, with the existing first-window
tail300 outside measurement. Direct observers retain every request/status/error
and join every measured request ID; no profiler, registered-lock proxy, pacing
or changed GIL/deadline/rate/cap policy. Async-loop CPU is nonexclusive, worker
spans overlap and cross-thread parent IDs are causal rather than containment.
Raw exception messages/locals/source text are excluded from both fatal paths.
Root0b6/private93d9 remain fixed; no other heavy runtime until drain.

The private two-file boundary-count extension separately qualifies205tests/82.19s,
explicit581type inputs0errors/30suppressed/82warnings, Ruff/format/diff and
independent review. First203passes/two fixture-path failures are retained; only
the owned basetemp moved into repository scratch to satisfy unchanged HTTP
worker guards. Receipt SHA
`78514ec49097f0dd414b2f64d82d56f0f7f0088e0cf0af905d623c4f764f3847`.
Parent contracts permit independent fixed service/HTTP maps with matching source
phases; the current stronger shared-map guide requires an explicit amendment
first. Root read full helper/guide diff: original CLI defaults/legacy artifacts,
strict present-map handling, all per-boundary minima and exact counts remain.
Code and guide remain private pending current trace completion and contract-first
import; no fresh benchmark geometry or acceptance is claimed.

Current HTTP phase trace completes every8000measured request/0errors and all8160
traces including160warmups, all guard/source/provenance checks and normal drain.
Result SHA `56d4ab7492fda746b858930945bc0aa5a08a4cb7af07fd3646f43310e4c7b4a1`;
interpretation SHA
`fa20319c43468fec4a235f827f837352efe1120f1637c8a83fc488325faa3c63`.
Same-request queue fraction averages61.6–69.3%; queuep9588.95–105.42ms. Worker
mean22.99–25.88ms/CPU3.81–4.48ms; every measured read has one fresh health SQL
statement/row and43authorization callbacks. File validation mean6.14–7.23ms
and query10.74–12.36ms dominate worker wall; serialization is sub-ms p95. These
are instrumented phase observations, not additive quantiles or unique GIL/kernel
proof. Remaining target is guarded reader lifecycle/query throughput.

After trace drain, Root applies boundary-count guide amendment first and exact
two-file helper/test package next. Import receipt SHA
`5f35881f0852aea8839b9198703285ce31dc3425f24fee1f1f5cb61cbdf6fdd9`.
Every boundary retains fixed matching source phases and all original floors,
rates, caps, concurrency, error/source checks and latency targets. New current
PRIMARY1238source-set
`3522b1d685575f34f11b2d2a63b8e7b3f6652d1766458ee530ce5269032b564a`,
manifest8eb813b8/sourcearchive915edca8 in ignored after-counts-import records.
Root joint checks pass: native project Pyrefly0errors/30suppressed/80warnings,
Ruff/format610files, docs225human/35helpers and185API/MCPtests/61.03s. API client
tests precede daemon API modules; freshbasetemp.scratch/d9ja1. These checks do not
replace fullscale or strictweb/build acceptance.

One measured-target private reader-lifecycle prototype is authorized from exact
current3522archive: stable strict READ policy plus uncached qualified owner read
transactions; fixed fresh health query skips unnecessary visibility registration,
while ordinary queries install the exact captured lease cohort. Preserve all
file/owner/currentness/credential, query/row/byte/time/progress and pool limits; no
health/result cache or heuristic SQL classifier. Cleanup must leave no captured
cohort on idle handles, expire every capability, retire unsafe readers and retain
failed-close handles/metadata. Backup's shared raw factory remains a separate
owned path; writer170 behavior stays unchanged. Root heavyweight checks finish
exit0 and runtime releases to that isolated implementation. No prototype adoption,
new fullscale geometry or acceptance is claimed; DBJ010 remains unread.

Human review9 passes on current3522:13pages,168prior/175current anchors preserved,
990local references,30syntax-only shell fences and1TOML parse. Receipt SHA
`235f9d303869b7bf4f11b409ed6419316e5758347b6fb11f504a710ab8ea4362`;
all1238start/end pins exact. Existing three SQLite and two server external URLs
remain unverified this turn; five new official170sources retain prior content
review. A checker false positive on an existing explicit HTML anchor is retained
and corrected without changing documentation. Dispositions preserve their full
prior record and now bind exact adopted writer/count contracts.

Private reader lifecycle targets actual repeated preparation, without health
result caching. Native same-API witness SHA
`3df098edc9e8443d659be33049d8c116597f9ffbe0c885dae0798d94bf3c854d`:
baseline health reads43/43/43authorization callbacks and4/8/12cumulative visibility
function registration/removal; candidate43/0/0 andzero functions. Every fresh
lease still executes identical health SQL and charges1statement/1row/159bytes
with matching DTO state. Targeted combined85cases pass/11.74s after retained
22pass/3fail and66pass/19fixture-assumption-fail attempts. Shared writer
accounting construction is preserved; private idle poisoning/cleanup fixtures
retain original native assertions under stricter policy. Broader15module
read/backup/privacy/API/MCP/jobs/native checks are active. Exact final types,
peer/package and actual performance are pending; Root3522 is unchanged and no
reader adoption or latency acceptance is claimed.

Private reader lifecycle completes593focused tests/219.80s and213final benchmark/
reader tests/33.45s. Full583explicit type inputs pass0errors/30suppressed/82warnings,
including582module identities and exact hyphenated helper definition. Ruff/format/
docs and independent runtime review pass. Qualification SHA
`d98f80a6d75666108e2b3bfca3baa30ea25cc60472e37bf2b8749ac3584dc9bb`;
Root exact seven-file archive/live-private modes/bytes/hash review SHA
`b094857073f02c8d10212ed87a664951adf534b449ded7ee50f57b23beaf3be3`.
Runtime824498a5/health51e5e2fc, candidate1239source-set3c0a2648, package SHA
`b4d5132fde0885bb216963ad327a6a3fdc37790628c3a19971018a60328c9c8e`.
Original writer170, backup/settings/file validation/fetch accounting and real
service/HTTP/concurrent driver/main/assessment AST remain unchanged. Minimal
early diagnostic tracing also records the fixed health entry so actual SQL/plan
coverage remains complete; its pre-fix missing-statement RED is retained. All
qualification sessions exit0. The next original→candidate→candidate→original
normal HTTP comparison is authorized with exact same geometry/defaults/guards.
Root3522 stays fixed. No reader adoption, fresh fullscale result, latency pass,
strictgate or Stage2 acceptance is claimed from functional qualification alone.

Actual normal reader HTTP four-arm comparison launches after exact review and
independent full source rehash. Runner98cc154a/hookc50c89fa, peer SHA
`def6f934c77c13fd73d02978e151e6532f6d9d3bdd1e99803c6b50056090e523`.
Original1 unit `hfcache-dbj009-reader-http-20261113-o1`, session7767; exact
command/log records in `.scratch/dbj-009/reader-lifecycle-http-pairs-1/`.
Original→candidate→candidate→original uses fresh owned corpora, same1000reads
per class/20readers/20warmups, production8SQL/4metadata,4CPU/8GiB, both source
phases, original eight windows and first-window post-read tail300. Original
limits/rates/caps/errors/currentness/denial/noDB/byte/intent/drain remain; no
profiler, phase/query/authorizer wrapper, pacing or GIL change. Candidate-only
initial reader-qualification observer forwards unchanged and identifies actual
owner controls after fixture cut. Root3522/private3c0a remain held. All four
outcomes and any failures remain pending; no Root reader adoption, fullscale
latency pass, strictgate or Stage2 acceptance is claimed at launch.

Reader HTTP comparison interim: original1 and bothcandidate arms each pass all
8000reads/0errors/guards and natural owner/worker/process drain. Original1 detail/
filesp95healthy102.40/118.09ms, outage112.69/114.12ms. Candidate1 healthy
Library/technical/detail/files70.35/66.43/60.85/72.68ms, outage74.82/68.70/64.87/
67.97ms; candidate2 healthy67.37/68.11/57.98/65.41ms, outage79.48/63.05/59.56/
72.24ms. Every candidate diagnostic class is below the unchanged target, but
tiny diagnostic results are not fullscale acceptance. Final original2 is active
unit `hfcache-dbj009-reader-http-20261113-o2`, session46615. Root3522 remains
held with no reader adoption until final result/source/drain. Conditional six-page
human amendmenta87108bf remains Proposed/ignored; exact writer170prefix retained.

All four reader HTTP arms complete valid with32,000reads/0errors, alloriginal
protocol/source/resource/default/currentness/byte/intent guards and actual owner/
process drain. Summary SHA
`7df2ec9d23b2ab9cef1f5e9fe39a52e5ebb8e256a4285fc5d2958525d2a4ec3a`;
Root review `bc8af319a3e3500d04bce85ad1c5d4f5211fc88d7163c824da956c1f32c85962`.
Both candidate arms beat both originals in all eight class/phases, pairedp95
reductions33.50–47.25%; all candidate classes meet the unchanged tiny diagnostic
target. Root adopts that useful repeated improvement: six-page contracta87108bf
applies first, read amendment170 becomes Accepted, then exact seven-file package
b4d5132f imports with all preimages/modes/hashes checked. Receipt SHA
`7592e88e68d5b68d52ddc187a8c3eec6e03c2fb5d72a4b8e89aae6c2a3b4df24`.
This is no fullscale or Stage2 acceptance.

Current Root joint checks pass: normal projecttypes0errors/30suppressed/80warnings,
Ruff/format611Python files, docs225human/35helpers and wireIR exact match. Human
review10 SHA
`4ea049891cee319d5f04b27d8e4e06af5a6d0e3a12066b262c0fd64b6a1d15bf`
checks13pages, preserves175oldanchors/177current,1003localrefs,30syntax-only
shell fences/1TOML with no findings; exact1239start/endpins. Six official source
URLs retain earlier content review; five old external URLs remain unverified.

Formal Source7 freezes1239inputs, source-set
`7df7bed0dedf20753bc083c607dbaa6b7c7237a376835b8e36b1dae7b7ac6fb9`.
Manifest `.scratch/dbj-009/benchmark-inputs-attempt-7.json` SHA
`1a7065203337c769d0470506fc288cf4016cea8c483894fc1ae66d56c1599445`;
source archive SHA
`841b8e200dcb3fbf1915444f9a1d51c41df5f15865842a375af745acc50b1d93`.
One final normal2000read service sizing run is authorized to choose fully fixed
per-boundary pressure counts under all original floors/rates/caps; then fresh
full10000repository baseline7/pressure7 run sequentially. No Source edits or
other heavy work during measured performance. Fullmatrix and unchanged strict
web/build gate remain blocked on their concrete prerequisites; DBJ010 unread.

Final new-reader normal service sizing completes8000reads/0errors/allguards and
actual drain, result SHA
`e88117bca699b4c4ee322bcfc94f3f2696c7a06f31738fb158dc66d7289ddf65`,
summary `c12f35bb798ed8743bc0d50e9126fdbf641a8710c251a695588d2001602461e2`.
Native progress2/3/2/2 and CAS12/13/11/13 per2000read Library/technical/detail/files;
read intervals4.197/3.881/3.268/3.613s, p9553.99/55.13/46.26/51.29ms.
No errors, profiler/pacing or changed24SQL/control4 geometry. Tiny linear100k
projection100/150/100/100progress does not prove required150for three classes.
Root preserves this limitation and requires actual fullscale rather than
relabeling or extending a run until green.

Before any full run, declaration SHA
`05b77a8c0ed5c24fd7a329755541487f27f379c8e611bbd0b81329ad5a671ad7`
fixes baseline1000samples/class and pressure service100000/class(currentcap),
HTTP20000/class, matching both source phases within each boundary. Pressure
retains all6000read/20reader/10s/150native/75CAS floors,20Hz/10Hz rates,2000/1000
producer ceilings,4CPU/8GiB and unchanged HTTP200/100ms/1.25targets. These
counts are declared evidence collection, not a sufficiency assertion.

Fresh full baseline7 now launches alone on exact frozen1239/7df7 Source, unit
`hfcache-dbj009-baseline-20261113-a7`, session98078. Exact command:
`rtk proxy systemd-run --user --unit=hfcache-dbj009-baseline-20261113-a7 --wait --pipe --property=CPUQuota=400% --property=MemoryMax=8G --property=AllowedCPUs=0-3 --working-directory=/home/tyler/Projects/hfcache /home/tyler/Projects/hfcache/.venv/bin/python -B /home/tyler/Projects/hfcache/scripts/benchmark-indexed-reads.py --workspace .scratch/dbj-009-benchmark-baseline-7 --repositories 10000 --files 34 --readers 20 --samples 1000 --warmup 20`.
Log `.scratch/dbj-009/benchmark-baseline-attempt-7.log`; no Source changes or
competing heavy work. Pressure7 is separately fresh and not launched yet. All
prior failed baselines/pressures and unused Source6freeze remain preserved.
Fullmatrix/strictgate/DBJ009/Stage2acceptance remain pending; DBJ010 unread.

Full baseline7 completes exit0, unitinactive/MainPID0, all1239Source7inputs exact.
Actual corpus10000repositories/1009834manifest rows;16,000measured reads with
zero errors, all warmups zero errors, all assessment checks PASS and fullscale
measuredTrue. Result SHA
`67758819bae8638f871033b48948eacfb81c5acea7409b97880bdc1e9cefa562`;
Root review `b92af45784742ed4805e668e5dd53489c899090888b474eee29d0263cc436884`.
HTTP healthy Library/technical/detail/files64.87/81.05/49.04/52.33ms; outage
71.19/69.39/48.90/56.04ms, all200/100ms targets and1.25ratios pass. Separate
cold Library/technical attempts still failHFAPI005 near1s and remain failures
in cold diagnostics; warm acceptance is not a cold responsiveness guarantee.

Fresh pressure7 launches only after baseline drains, session85214, unit
`hfcache-dbj009-pressure-20261113-a7`, exact command:
`rtk proxy systemd-run --user --unit=hfcache-dbj009-pressure-20261113-a7 --wait --pipe --property=CPUQuota=400% --property=MemoryMax=8G --property=AllowedCPUs=0-3 --working-directory=/home/tyler/Projects/hfcache /home/tyler/Projects/hfcache/.venv/bin/python -B /home/tyler/Projects/hfcache/scripts/benchmark-indexed-reads.py --workspace .scratch/dbj-009-benchmark-pressure-7 --repositories 10000 --files 34 --readers 20 --samples 20000 --warmup 20 --authority-pressure --service-workload-samples library=100000 --service-workload-samples library_technical=100000 --service-workload-samples detail=100000 --service-workload-samples files=100000`.
Log `.scratch/dbj-009/benchmark-pressure-attempt-7.log`. Both maps exactly match
prelaunch declaration05b77a8c, and all existing criteria/caps/defaults remain.
Pressure outcome/write floors/fullscale latency, strictgate and DBJ009/Stage2
acceptance remain pending. No Source edits or competing heavy work.

Pressure7 interim failure (2026-11-13 19:05 UTC): a single read-only snapshot
records completed service Library and technical classes with 100,000 reads each
and zero read errors, but each staging importer stopped with HFAPI005 after
185/186 units around the configured 64 MiB WAL checkpoint threshold. Library
committed 228 native progress rows and 697 CAS Saves within its measured window;
technical committed 206 progress rows and 727 Saves. Those floors do not excuse
the importer errors. Pressure7 cannot pass the existing acceptance criteria.
The remaining matrix continues on frozen Source7 without competing heavy work;
retain its final failures, results and actual drain. Interim receipt
`.scratch/dbj-009/pressure7-live-failure-readonly-1.json`, SHA
`b4a527098c0af5e50375af6c055659de32bb21a8fa2912822c9b437659966605`.

Read-only investigation finds checkpoint authorization replacement expires the
main writer's prepared statements, while a queued unit's original absolute
deadline also includes checkpoint time. The current observations do not uniquely
prove which part caused HFAPI005. An isolated candidate is being prepared from
exact Source7 with a checkpoint-only native handle on the same owner/writer
thread, so main strict authorization need not change. It grants no application
SQL or new queue/lane, preserves the exact PASSIVE comparison and existing ignored
TRUNCATE status, and changes no deadline, cadence, rate, cap or durability setting.
Contract-first amendment and native qualification are prerequisites to adoption.

Independent bounded design audit SHA
`10238f4e09912fd67f1952108cfbd4578bd84b7d1aaac9faaceafdf08b4ee44b`
qualifies that proposal conditionally, not its implementation or performance.
MAIN retains its creator-thread close restriction; an unexplained failed MAIN
close must retain the native handle and owner flock, close admission and refuse
ownership release pending process recovery. Only the maintenance handle may
allow close retry after the writer joins, under the existing close mutex; its
SQL remains writer-thread-only. Candidate code and contract preparation are
isolated. No runtime probes/tests/DB writes are authorized concurrently with the
measured pressure run. Strict gate, DBJ009 and Stage2 remain unaccepted; DBJ010
remains unread and stages3–5 draft.

Pressure7 final result: exit1 after 30min4.436s, 37min5.389s CPU, 2.6GiB peak
memory. The unit has MainPID0 and no remaining control group. All 1,239 Root
source inputs remain exact Source7. Result SHA
`f33c319d283f1796a879feec3fc9a6ed30af4891485f1f5089f398330cf2bfdc`;
complete Root review SHA
`e5c67bfee0d5e823804e7c7e8015ac4debc9a19aed572245e48b5a37978d4287`.
Seven service classes complete 100,000 reads each with zero read errors. The last
source-blocked files class aborts at 31,742/100,000 reads with 18 HFAPI005 read
errors after a CAS GET HFAPI005 stops that producer. Four completed classes have
required importer errors. The HTTP matrix is not run because the service sample
is incomplete. Assessment records 39 failed checks and full_scale_measured=False;
none is accepted or relabeled. Total measured reads731,742/errors18.

The native producer actually exits0 and closes. Its 1,287 retained native progress
rows equal observed commits, and 4,984 CAS commits equal resource-version and audit
deltas. Actual-byte proof, frozen intent and no-invented-terminal-outcome checks
hold, while the producer error and resulting needs_attention remain preserved.
Successful drain is not successful pressure acceptance. Root releases the sole
heavy-work reservation to isolated checkpoint-role qualification; no competing
Root checks run. Fresh current-source full-scale baseline/pressure and the strict
gate remain concrete prerequisites, and DBJ010 remains unread.

Checkpoint-role qualification begins in the private exact Source7 mirror. Native
regression RED2 fails as intended in2.87s: a real forced 1MiB WAL-threshold
checkpoint changes MAIN authorizer installations4→6. RED1's separate fixture
assumption failure (an incomplete controller-generation FK setup) is retained;
the corrected fixture uses an independent probe INSERT. Initial candidate
snapshot6c62fd0a passes that one native reuse case in2.45s, which is not package
qualification or Root adoption. Concurrent independent source review identifies
missing per-connection settings/readback, unqualified checkpoint/schema policy,
and a failed-reentry latch escaping through an ordinary SQLite-error branch.
Those concrete findings must be repaired and tested before qualification closes.
Root Source remains7df7; private native tests own the sole heavy reservation.

Checkpoint-role snapshot2 SHA
`b63e0d744b03a7c3795a63c170695652ded495c82c0b85da65a13c44a10fd536`
addresses those three findings. The swallowed-reentry regression first fails
meaningfully in4.54s (writer remains alive without a next request); the repaired
native reuse/reentry pair passes2tests/2.66s. Independent static review SHA
`583324bfa72137338fdea12415c5c9ef9e51d283204016b59d38317a5112ae68`
passes38 structural checks, including unchanged ordinary unit/actual-COMMIT path,
main authorization/qualification, READ/backup/settings/files/schema/migrations and
configured constants. Root reads the exact Source7 diff and finds no additional
code blocker. Broader native failure/close/constructor-GC qualification, types,
final package and performance remain pending; this is no Root adoption.

Checkpoint-role final private qualification passes562 affected tests/252.39s,
26 native cases/6.15s and3 actual constructor/GC process cases/4.02s. Corrected
checkpoint/writer selection also passes51/7.00s. Fresh explicit584 type inputs
include all583 source/test module identities plus the actual benchmark helper:
0errors/30suppressed/82warnings. Ruff/format613files, documentation and diff
checks pass. All owned sessions terminate and the private process scan is empty.
Exact commands, workdirs, sessions, results and log hashes are retained in
`.scratch/dbj-009/checkpoint-role-prototype-1/qualification-final-1.json`, SHA
`8dde925926ccee2ad2cf8bcbae378d7926d1ea68cbaa25c56d272a5358595ae6`.
Private1240input source-set8219caaf; Runtime35378013, new checkpoint tests
a3ef6b29 and writer testsd0449bfd are the only three owned paths. Package SHA
`26bfe76190023f28a8b726b80309067371931abe781c7a4785a327abd906566f`.

Retained failed attempts include32pass/14obsolete counter-witness failures,
four meaningful pre-fix typed-close failures, and3setup errors before GC test
bodies because the private .scratch parent was absent. The corrected witness
observes actual maintenance PRAGMAs and unchanged MAIN authorization; all14
forbidden-SQL assertions remain. A fresh owned GC leaf then passes. Earlier
threshold/reentry RED results and all19 attempt logs remain. Command-attribution
supplement SHA
`0f1c5c57988997c1898de969f241592d888fa62854eaeb96abaddae0352da53c`
distinguishes byte-identical final353 checks from the earlier ce4784 style-only
variant. RED1's exact command is recovered; RED2's exact argv and the reentry
RED's argv/session/launch-time byte pin are unavailable after context compaction
and explicitly unknown. No missing flags or provenance is invented.

Independent final static/package review SHA
`b012b86961a6873071742943248eae405e99161f7c4fa46550f6da675a499c6b`
and attribution addendum61ded658 pass. All three archive members match qualified
bytes/modes/kinds, all Root1239 and private1240 pins are independently rehashed,
and all four concrete review findings are repaired. Root independently reads the
runtime diff, full native tests, writer retargeting and constructor-GC draft;
all prior native function ASTs and integrated GC literal/function ASTs remain
equal. The real process cases clear caller/Future exception graphs before GC,
retain weak owner/native references through the fatal registry, refuse an
independent process's flock and real constructor, and reopen the same inodes
only after actual child exit or proven joined maintenance close.

Root adopts contracts first: five exact human pages with only checkpoint
Proposed→Accepted promotion, followed by the exact three source files. Import
receipt SHA
`70b0a373dbcd3702403e5eb251e0c0e321e15140a1465f2110293de8719f02d2`.
New Root1240 source-set
`343c5e8d454005c2e4622012c3d8c4dc85f1d70f1413071be840a7a19f9890b8`.
Normal combined-tree types pass0errors/30suppressed/80warnings, Ruffcheck and
format1235files pass, documentation alignment225human/35helpers passes, and
browser wire IR exactly matches. Actual adopted human review11 passes13pages,
177old→178current anchors,1014local refs,30syntax-only shell fences/1TOML and
zero findings. Review SHA
`4dc69a8cbde959f72dc53f835fbe3180c7cda0e47e977b7ee19c3646ab3989ef`;
11official source URLs have prior content review,5older external URLs remain
unverified. No schema/checksum, public DTO, worker/MCP14, rate/cap/default,
absolute-unit deadline or actual-COMMIT guard changes.

Formal Source8 freeze retains1240inputs and source-set343c5e8d. Manifest
`.scratch/dbj-009/benchmark-inputs-attempt-8.json` SHA
`f37ebbbe98afceddbf3fa41ffedcbf7c22c8898e1be55d81886e111227e93ccd`;
source archive SHA
`0d3d676429e779c041496828d9e28384f1a5130320d74448fd7999781a9d7f6a`.
One ordinary uninstrumented sizing diagnostic is predeclared, SHA
`a7ff9834732ffc32371972d263469428a527d233fc86f3a4d8584aea9fcbcde8`:
8repositories/34files/20readers/6000samples per class, boundary and source phase,
20warmups, native pressure and unchanged production HTTP8SQL/4metadata,
service24SQL/4control, rates/caps/guards,4CPU/8GiB. It is not full-scale
acceptance; any floor/error/latency failures remain actual diagnostic results.
No profiler, pacing, hook or extended read window is added.

Sizing8 launches alone, session16672, unit
`hfcache-dbj009-sizing-20261113-a8`, exact command:
`rtk proxy systemd-run --user --unit=hfcache-dbj009-sizing-20261113-a8 --wait --pipe --property=CPUQuota=400% --property=MemoryMax=8G --property=AllowedCPUs=0-3 --working-directory=/home/tyler/Projects/hfcache /home/tyler/Projects/hfcache/.venv/bin/python -B /home/tyler/Projects/hfcache/scripts/benchmark-indexed-reads.py --workspace .scratch/dbj-009-benchmark-sizing-8 --repositories 8 --files 34 --readers 20 --samples 6000 --warmup 20 --authority-pressure`.
Log `.scratch/dbj-009/benchmark-sizing-attempt-8.log`. Keep Source frozen and
all other heavy checks stopped. After actual drain, use its count evidence to
predeclare a fresh full10000repository baseline/pressure pair, then require the
unchanged strict web/build gate. Source7 pressure failure and cold limitations
remain preserved. DBJ009/Stage2 remain unaccepted; DBJ010 unread, stages3–5draft.

Sizing8 completes exit1 with all96,000 requested reads, zero read/warmup/importer/
producer errors and no fatal exception. All eight HTTP p95 values58.71–72.67ms
meet the unchanged targets and outage ratios. Its16 native-pressure checks fail
their actual short-window write floors; it is not a full-scale pass. Service
progress per6000reads18/18/16/15 then15/15/13/12, CAS39/41/38/40 then42/41/38/40;
HTTP progress92/78/64/62 then66/63/61/59, CAS148/146/134/144 then148/149/136/143.
Both native producers actually close/exit0;131service and711HTTP progress rows
equal observed commits,326/1269 CAS commits equal version/audit deltas, and all
actual-byte/frozen-intent/no-invented-terminal proofs hold. Resulting partial
needs_attention states remain. MainPID0/control group empty;1240Rootpins exact.
Result SHA
`2085984cfd29aaa1793f7af772a7390d068095747af5bd131cbd5139dc92a56a`;
review SHA
`7f118e7e759a4d389105877fbf6bd115dbb4bc66287ac06626f6a4a8db1cb770`.

Before any full run, Source8 declaration SHA
`5748068686d6b1a8d06c291dad16fd40037186903bd6934a7a70f7d6a0d78e6a`
fixes baseline1000samples/class and pressure service100000/class(currentcap),
HTTP Library24000/technical28000/detail32000/files36000. Each boundary's class
counts match both source phases. HTTP counts use observed tiny counts with later
prefix headroom; neither extrapolation nor the retained service100k cap guarantees
the full required floors. Actual fullscale completion/errors/floors/caps remain
decisive. All6000read/20reader/10s/150native/75CAS floors,20Hz/10Hz rates,
2000/1000 producer ceilings,4CPU/8GiB and HTTP200/100ms/1.25targets stay unchanged.
No adaptive extension, pacing or relabeling is permitted.

Fresh full baseline8 launches alone on Source343c/1240, session44190, unit
`hfcache-dbj009-baseline-20261113-a8`, exact command:
`rtk proxy systemd-run --user --unit=hfcache-dbj009-baseline-20261113-a8 --wait --pipe --property=CPUQuota=400% --property=MemoryMax=8G --property=AllowedCPUs=0-3 --working-directory=/home/tyler/Projects/hfcache /home/tyler/Projects/hfcache/.venv/bin/python -B /home/tyler/Projects/hfcache/scripts/benchmark-indexed-reads.py --workspace .scratch/dbj-009-benchmark-baseline-8 --repositories 10000 --files 34 --readers 20 --samples 1000 --warmup 20`.
Log `.scratch/dbj-009/benchmark-baseline-attempt-8.log`; fresh10000repository/
34file corpus. No Source edits or competing heavy checks. Pressure8 is separately
fresh and not launched; strict gate and DBJ009/Stage2 acceptance remain pending.

Full baseline8 completes exit0 in5min4.255s, unitinactive/MainPID0. All1240Source8
inputs remain exact. Actual10000repositories/1009834manifest rows and16,000
measured reads complete with zero read/warmup/importer errors; full-scale measured
True and every required check passes. Result SHA
`9485b2155628be92b3bc3609b3bc65d3b2bcb2d0c40a0b0817d2e118bb6fec0d`;
Root review SHA
`b953c51ebec8cb05f078c73a91851f37e659d7efa7dddc7f89da021c02c12c47`.
HTTP healthy Library/technical/detail/files p95ms68.62/80.53/46.81/55.77;
outage64.60/75.46/51.94/55.77. Original200/100ms targets and1.25ratios pass.
Separate cold Library/technical attempts still failHFAPI005 at1006.85/1004.60ms;
those failures and the warm-only guarantee remain, without relabeling.

Fresh pressure8 launches only after baseline drains, session70464, unit
`hfcache-dbj009-pressure-20261113-a8`, exact command:
`rtk proxy systemd-run --user --unit=hfcache-dbj009-pressure-20261113-a8 --wait --pipe --property=CPUQuota=400% --property=MemoryMax=8G --property=AllowedCPUs=0-3 --working-directory=/home/tyler/Projects/hfcache /home/tyler/Projects/hfcache/.venv/bin/python -B /home/tyler/Projects/hfcache/scripts/benchmark-indexed-reads.py --workspace .scratch/dbj-009-benchmark-pressure-8 --repositories 10000 --files 34 --readers 20 --samples 24000 --warmup 20 --authority-pressure --service-workload-samples library=100000 --service-workload-samples library_technical=100000 --service-workload-samples detail=100000 --service-workload-samples files=100000 --http-workload-samples library=24000 --http-workload-samples library_technical=28000 --http-workload-samples detail=32000 --http-workload-samples files=36000`.
Log `.scratch/dbj-009/benchmark-pressure-attempt-8.log`. Counts match prelaunch
declaration57480686, alloriginal floors/caps/rates/defaults/targets remain. Before
pressure, home has4.6GiBfree; preserve all prior artifacts and recheck capacity
after drain. Source frozen343c/1240 and pressure8 is the sole heavy workload.
Actual pressure outcome, old008-wheel current-source drill and unchanged strict
gate remain required; DBJ009/Stage2 unaccepted, DBJ010 unread, stages3–5draft.

Pressure8 first-class interim: completed100000 service Library reads/0errors,
p95=67.91ms. Importer completes199units with no errors through observed maximum
WAL67,378,512bytes (above64MiB), selected generation unchanged. The measured
231.008s window contains226new native progress commits and701CAS Saves, both
floors met; native errors empty, one retained refusal. One bounded read-only
completed-class receipt SHA
`e3ad13ce1df3fd9339dbfe72b10ec9b4ef6a90ad501ae7e27902d2ae41ddde45`
records stable snapshotd5b8b701. This is useful first checkpoint/load evidence,
not full-matrix acceptance or unique causal attribution. Pressure8 continues
alone on frozen Source343c; no Source edits or competing heavy work.

Pressure8 final result FAILS: exit1 after30min38.633s, unitMainPID0 and control
group drained. All1240Source8 inputs remain exact. Result SHA
`4e6bbcce17adf8ec725b5d1f1c9f1bec1a4b4a41ca33045e9495054ba977c5cc`;
Root compact review SHA
`feac9ceda755075866cf3236f69dc5a38bc3ca3c78ff03b3cff4e84ad7bc5f7b`.
Total740802reads/20errors. Seven service classes complete100000samples each;
their progress commits226/162/158/160/159/158/154 all meet150 and CAS701/710/
620/659/703/711/615 meet75. The first five classes have zero read/importer
errors. Source-blocked technical has2HFAPI005 read errors and an importer
HFAPI005 after203units atWAL21.35MiB/oldest reader1.007s, below the64MiB
checkpoint threshold. The last files class aborts at40802samples/18readerrors,
65progress/269CAS after a CAS Save expected_version5005 failsHFAPI005 in1.245s.
HTTP pressure is not run. No measured full-scale or Stage2 pass is inferred.

The producer actually closes/exits0 and preserves needs_attention. Its1254native
progress rows equal observed commits, and5004CAS commits equal version/audit
deltas; actual-byte/frozen-intent/no-invented-terminal proofs hold. These facts
do not excuse the producer failure or incomplete matrix. Pressure7's earlier
failure remains separately preserved.

Bounded read-only investigation finds no5000branch, audit pruning or Library
response-history serialization; the immutable audit/version rows remain indexed
and the Save unit is fixed seven statements. CAS count5004 is currently a
correlation, not a demonstrated threshold. Native per-report accounting/prefix
work grows with retained message history. A separate hypothesis is shared-process
benchmark record retention causing a stop-world memory/GC pause:18simultaneous
read budget errors occur after roughly740000 collected samples. Neither cause is
established. Root permits one bounded pure-memory probe of the immutable failed
results graph under4CPU/8GiB, with GC duration/thread-heartbeat observations only;
no database access, Source changes, collector tuning or qualifying benchmark.
All other investigation remains static. Do not start another full matrix or
weaken budgets/guards/floors without a concrete evidence-backed repair.
Actual old-wheel drill and strict gate remain blocked on passing current-source
full pressure. DBJ009/Stage2 remain unaccepted; DBJ010 unread, stages3–5draft.

One pure-memory diagnostic completes exit0, session46107, owned unit
`hfcache-dbj009-gc-attribution-20261113-a1`. Exact command:
`rtk proxy systemd-run --user --unit=hfcache-dbj009-gc-attribution-20261113-a1 --wait --pipe --property=CPUQuota=400% --property=MemoryMax=8G --property=AllowedCPUs=0-3 --working-directory=/home/tyler/Projects/hfcache /home/tyler/Projects/hfcache/.venv/bin/python -B /home/tyler/Projects/hfcache/.scratch/dbj-009/gc-attribution-1/run.py`.
It reads only immutable failed results4e6bbcce, imports no app, opens no DB and
changes no Source. Decoded740802sample records leave1514901tracked objects.
Three bounded forced generation2 collections in that one memory probe take
286.44/284.68/284.85ms; a Python heartbeat records matching pauses. JSON decode
takes2902.53ms but is separately labeled, outside application work. Result SHA
`84c38340a6176e1763c2c8398b4d6181d292ff346302365435a59819da5bb628`.
This is negative evidence for an isolated one-second GC explanation, not proof
that GC cannot amplify contention. Decoding loses live aliases/tracking/aging,
contexts and threads. No collector threshold, GIL or runtime tuning is adopted.

Static CAS/history review SHA
`014db59dca8455634438d0aebcd4dec2ede49adfa5e83e9b2df29d02434de6de`
confirms no5000threshold. Native messages grow1254 while retained events remain
bounded256/1MiB; per-report aggregate usage scans grow, whereas CAS does not
scan message history. ReportHFAPI005 atsequence832 precedes finalCAS5005 by
roughly600s. A single bounded last-files reproduction is being prepared on an
owned8repository fixture, with actual native history/CAS preconditioning and
retained JSON graph plus natural-GC/request-phase timing observers. It must
forward original operations, rates/caps/deadlines/VM handlers unchanged; no
profiler, collector tuning, pacing or acceptance claim. Concrete runner review
precedes launch; no further whole-matrix run is authorized by diagnostic facts
alone. Root Source remains343c/1240, all Stage2 limits unchanged.

The one targeted diagnostic is concrete and launches after Root full code read
and independent exact review SHA
`421175466b56475105de974a035a2d5d0065ab07dbca717154d2cd5610b02ac5`.
Ignored runner167005c8/observer43d716fc are sealed0444; preflight6cadac64
verifies1240Source343c bytes/modes, Python3.14.6, exact original writer deadline
lambda and fresh output. Native preconditioning uses one original pressure
window to1150 actual committed reports within180s and existing2000/1000per-window
ceilings; with the worker paused, ordinary GET/Save/native confirmation fills
the total to5000CAS. Original intent1 remains frozen. Decoding prior740802record
graph happens paused, followed by one original files-only100000sample/20reader/
20warmup service measurement with normal native writers/importer and denial.

Only bounded diagnostic timing observers are added: natural GC callbacks,
heartbeat and pre-outcome selected Get/Save/report/snapshot/guard/query/Future
phases. Original calls, outcomes, context-manager semantics and exact1000-VM
deadline closure continue; no process/global clock replacement, profiler,
collector policy, rate, cap, budget or pacing change. Rings can evict old detail;
observer overhead, overlap and decoded-alias/generation limits are explicit.
Failed preconditioning must remain incomplete, without automatic retry.

Root launches alone, session5514, unit
`hfcache-dbj009-last-files-gc-20261113-a1`, exact command:
`rtk proxy systemd-run --user --unit=hfcache-dbj009-last-files-gc-20261113-a1 --wait --pipe --property=CPUQuota=400% --property=MemoryMax=8G --property=AllowedCPUs=0-3 --working-directory=/home/tyler/Projects/hfcache /home/tyler/Projects/hfcache/.venv/bin/python -B /home/tyler/Projects/hfcache/.scratch/dbj-009/last-files-gc-phase-1/run.py`.
Log `.scratch/dbj-009/last-files-gc-phase-1/run.log`; output owned
`.scratch/dbj009-last-files-gc-1/`. Outcome/actual drain remain pending. Source
and human contracts remain unchanged, no other heavy work; DBJ009/Stage2
unaccepted, DBJ010 unread.

The bounded last-files diagnostic completes exit0 in5min9.547s. Actual
preconditioning records1150native commits and790CAS in84.907s, then fills
exact5000CAS whilepaused in19.732s, current version5001; intent1 unchanged.
All100000 measured files reads complete/0errors, p95=56.67ms, with170new
progress commits/683CAS over195.900s, importer172units/0errors. All16guard checks
pass. Outcome is NEGATIVE_no_HFAPI005, not acceptance. Result SHA
`399ec021cffc6d58d3d66e295ffae6837399bb78421708ae98b23a3a73d6aed8`.
UnitMainPID0/control group empty, producer closed/exit0, writerdead/lock-1,
all1240Source343c pins exact. Final1323native rows equal observed commits;
5686CAS equal version/audit deltas and partial needs_attention remains honest.

Natural measured generation2 GC takes435.490ms with matching435.119ms heartbeat
gap, without a deadline failure. All2216 selected top calls remain, while36754
of44946 detailed spans are evicted by the declared8192ring; early-GC detailed
SQL attribution cannot be invented. High native/CAS history plus the decoded
prior-record graph alone is insufficient to reproduce the failure in this
8repository fixture. This is neither exoneration nor a unique cause finding.
Source and product contracts remain unchanged. One-factor full10000repository
projection/importer reproduction using the same bounded last-files driver is
being considered after actual interval review; no automatic extra run or Source
optimization is authorized by this negative result alone. Strict gate/old-wheel
drill remain blocked on passing full pressure; DBJ010 unread.

Diagnostic1 exact independent interpretation SHA
`3febccefc41187aa05817658d56939d88c17ee4b45e20ac136547da724cc7904`
confirms the negative and limits. All selected top calls are retained:1364GET
p95=48.75/max88.86ms,682SAVE p95=135.20/max196.13ms (oneHFAPI009 preserved),
170REPORT p95=1074.31/max1374.54ms with p95threadCPU50ms. Detailed late-ring
retention spans dominate pre-write time; writer guard body p95=69.3/max86.2ms,
guard enter p95=0.205ms, no demonstrated registry-stability bottleneck. These
overlapping spans cannot be summed or extended beyond retained evidence.

Root authorizes one bounded comparison with the same driver/observer and only
the full10000repository corpus plus owned output paths changed. Exact runner
61531fd6, unchanged observer43d716fc, small diff f19ba02d and preflightbf457825
are sealed0444. Independent diff review SHA
`9b3f61f0dd9b5c0866a70fca99e5ccbc5e8ee1ec88df457000c2d88e91fc9b35`
confirms only those four literal replacements. Root reads that complete diff;
all history preconditioning, original100000file reads/20readers, rates/caps/
budgets/denial/guards/drain checks remain. This tests full projection/importer
consequences jointly; it does not isolate GC or establish acceptance.

Diagnostic2 launches alone, session91837, unit
`hfcache-dbj009-last-files-gc-20261113-a2`, exact command:
`rtk proxy systemd-run --user --unit=hfcache-dbj009-last-files-gc-20261113-a2 --wait --pipe --property=CPUQuota=400% --property=MemoryMax=8G --property=AllowedCPUs=0-3 --working-directory=/home/tyler/Projects/hfcache /home/tyler/Projects/hfcache/.venv/bin/python -B /home/tyler/Projects/hfcache/.scratch/dbj-009/last-files-gc-phase-2/run.py`.
Log `.scratch/dbj-009/last-files-gc-phase-2/run.log`, owned output
`.scratch/dbj009-last-files-gc-2/`. Before launch home has3.1GiBfree, full fixture
estimated0.76GiB; no cleanup or artifact move. Root Source343c/1240 frozen,
no Source/human-doc changes or other heavy work. Result and actual drain pending.

Diagnostic2 completes exit0 in8min0.822s: all100000file reads/0errors, all16guards
pass, valid NEGATIVE_no_HFAPI005. Result SHA
`2c30c43bcbc1354001e7760480329fa1c99ebf834a01a601137435d8d1c140cf`.
Measured p95=56.65ms,169native progress commits/683CAS in195.622s, importer174/
0errors. Natural measured generation2 GC lasts376.074ms, with376.696ms heartbeat
gap, without a deadline failure. Actual1150native preconditioning takes84.707s,
paused CAS fill reaches5000/version5001, decoded graph740802records retained.
Full Source343c/1240 exact; producer exits0,1321native=observedcommits,
5685CAS=version/audit, writerdead/lock-1, unitMainPID0/control group empty.
High history plus full projection/importer and approximate prior graph still
does not reproduce the original long-run failure. No unique cause or acceptance
is inferred, and pressure7/8 failures remain.

The measured observer footprint itself is concrete: roughly740000 retained
record/facts pairs produce1.5million GC-tracked dictionaries and observed
376–435ms natural pauses. Parent requirements preserve every attempt and final
JSON fact, not indefinite live Python dictionary identity. A minimal private
harness proposal will losslessly encode only completed record history between
windows, preserving every ordinal, timestamp, latency, byte count, fact and error
and equivalent final JSON. No live application/query/worker behavior changes.
Packing must occur only after the actual native window AND importer exit at the
final completed boundary; the existing warmup checkpoint occurs inside active
ImportPressure and cannot pack. Concurrent measurement, current dictionaries,
HTTP request-ID join and all statistics remain unchanged. Immutable completed
history semantics, equivalence checks and tracking-footprint evidence are
required before contract-first adoption. No collector/GIL/profiler/budget/rate/
cap/pacing adjustment, lost records, outcome filtering or unique-cause claim.
Fresh unchanged-criteria full-scale comparisons remain decisive afterward.


### Completed-history correction qualified and adopted; fresh Source9 pair pending

Root adopted the one-page performance contract ddbd47fc before the exact three-file
benchmark/test package 94eaced2. Import receipt
`.scratch/dbj-009/completed-records-prototype-1/root-source-import-1.json` SHA
`0ba34dae83a187648f081013543d0043e0913fbc5af0a14b141996ea2beb4ab5`
preserves all four preimages; the other 1236 source paths remain exact Source8.
No application, runtime, schema, worker, public wire, dependency or MCP behavior changed.
Qualification a43e76eb and independent final review 5c1d52b9 bind216 tests PASS84.58s,
two annotation-only tests PASS1.87s,584 explicit type inputs0errors/30suppressed/82warnings,
613 Ruff/format inputs and docs225human/35helpers. Earlier RED,212 setup errors,
213PASS/2codec-interface failures and7test-only inference errors remain recorded;
exact nine pytest commands/log pins are in command-attribution-addendum-1.json
SHA3473bacd. This is functional qualification, not performance acceptance or cause proof.

Completed history is opaque immutable bytes/count with named detached snapshots.
Pack only after proven importer exit and native producers paused; unproven drain
keeps the list and errors without waits. Existing warmup checkpoint may decode one
prior class with importer active/native paused; decoded graphs drop before measured
entry. All ordered attempt arrays and measurements survive JSON unchanged. No GC
tuning, pacing, request/count/floor/rate/cap/threshold/driver change.

Root normal postimport checks: `rtk proxy .venv/bin/pyrefly check` session47656
exit0/0errors30suppressed80warnings; Ruff check/format1235 PASS;
`rtk proxy .venv/bin/python scripts/check-docs.py`1122 exit0/225+35;
`rtk proxy .venv/bin/python scripts/export-web-contracts.py --check`98530 exit0/IRexact.
The private explicit584-input type proof remains separately attributed.

Source9 freeze1240 paths dc99c954, manifest17e428ae, archive dcb496af.
Original pressure8 failure cause remains unresolved; both bounded diagnostics were
negative, and reducing proven avoidable observer memory does not establish cause.
Home free space fell to450498560bytes; no old artifact was deleted or moved.
After reading environment policy and host/mount metadata, Root created exclusively
owned UID1000/0700 `/tmp/d9s9` with exact mirror `/tmp/d9s9/r`; all1240 bytes, modes,
kinds and symlink target match Root. Creation receipt568baeec records rootfs
10183835648bytes free. Own locked mirror environment sync is pending. New baseline
and pressure must both use this mirror/filesystem and unchanged4CPU/8GiB policy.
Rootfs versus earlier home runs is a confound; no production/NFS or unique cause
inference. Strict gate stays in OriginalRoot; only two retained pytest basetemps
may use private `/tmp/d9g9` per independent review5d5d0e2b.

DBJ009 remains in progress. Fresh pair, current actual old-wheel drill, final strict
gate and subsequent DBJ010 remain required. No installed/deployment/live-calendar
authority is added; Stage3–5 remain draft.

Human review12 aee13bd2 PASS:13pages178anchors1014localrefs30bash-n/1TOML, no findings; all1240Source9 same at exit. Mirror own locked `uv sync --locked --extra server --extra mcp --python /home/tyler/.local/share/uv/python/cpython-3.14.6-linux-x86_64-gnu/bin/python3.14` exit0; cross-filesystem full-copy warning retained. Environment receipt7f53fdd6 proves own prefix,Python3.14.6/SQLite3.53.1,138loaded origins in mirror,90distributionversions equal Root, no PYTHONPATH/PYTEST_ADDOPTS, all1240source inputs exact.

Source9 fullpair predeclared in `.scratch/dbj-009/fullscale-attempt-9-declaration.json` SHA`7f696c2ec13285d0d7e8353d9025b76aa12304b72eb9af92f7d6c355e594b1f0` before baseline launch. Retain Source8 maps:baseline1000each;pressure service100000each/HTTP24000Library28000technical32000detail36000files; match phases within boundary. Same10000repos34files20readers20warmup4CPU8GiB/CPU0-3; all floors, rates, caps, budgets and targets unchanged. Fresh mirror .scratch/b9,p9 on same rootfs; historical home results are no comparison control or unique cause proof.

Fresh baseline9 launched session56430 with exact command:
`rtk proxy systemd-run --user --unit=hfcache-dbj009-baseline-20261113-a9 --wait --pipe --property=CPUQuota=400% --property=MemoryMax=8G --property=AllowedCPUs=0-3 --working-directory=/tmp/d9s9/r /usr/bin/env -u PYTHONPATH -u PYTEST_ADDOPTS /tmp/d9s9/r/.venv/bin/python -B /tmp/d9s9/r/scripts/benchmark-indexed-reads.py --workspace .scratch/b9 --repositories 10000 --files 34 --readers 20 --samples 1000 --warmup 20`.
Stdout/stderr retained in `.scratch/dbj-009/benchmark-baseline-attempt-9.log`;
workspace `/tmp/d9s9/r/.scratch/b9`. Prior metadata scan found zero running
`hfcache-dbj009-*` units. Source9 stays frozen; no competing heavy workloads.

Baseline9 session56430 exits0 in5min9.217s,1Gpeak/4min16.004sCPU. Actualresult `/tmp/d9s9/r/.scratch/b9/results.json` SHA`64c9f6aa45928e966def62ffa7533944ea6cb2810cd5d0049c37a74837996ff5`; compactreview `.scratch/dbj-009/fullscale-baseline9-review-1.json` SHA`6d0569a75886775313bb1d426bfea39093c92541823e98a4d6d993a32213c3a3`. All16classes/16000reads/0read,warmup,importer errors; allmeasuredchecks andfullscalepass. HTTPhealthyLibrary/technical/detail/files p95=67.92/72.13/51.87/52.72ms;outage62.34/80.72/44.88/55.40ms, alltargets/ratios pass. Allcompletedrecordhistoriespacked withactualquiescence. All1240RootandmirrorSourceinputs exactdc99;allloadedsourcepinsmatch. MainPID0/inactive/success/emptycgroup. ColdLibrary/technical HFAPI0051005.70/1003.90ms remainactualdiagnosticfailures; warmacceptance isnotcoldguarantee. Rootfs9288564736bytes/Home447721472bytes freebeforepressure;noartifactsremoved/moved.

Pressure9 launch exactcommand:
`rtk proxy systemd-run --user --unit=hfcache-dbj009-pressure-20261113-a9 --wait --pipe --property=CPUQuota=400% --property=MemoryMax=8G --property=AllowedCPUs=0-3 --working-directory=/tmp/d9s9/r /usr/bin/env -u PYTHONPATH -u PYTEST_ADDOPTS /tmp/d9s9/r/.venv/bin/python -B /tmp/d9s9/r/scripts/benchmark-indexed-reads.py --workspace .scratch/p9 --repositories 10000 --files 34 --readers 20 --samples 24000 --warmup 20 --authority-pressure --service-workload-samples library=100000 --service-workload-samples library_technical=100000 --service-workload-samples detail=100000 --service-workload-samples files=100000 --http-workload-samples library=24000 --http-workload-samples library_technical=28000 --http-workload-samples detail=32000 --http-workload-samples files=36000`.
Log `.scratch/dbj-009/benchmark-pressure-attempt-9.log`,freshmirrorworkspace
`/tmp/d9s9/r/.scratch/p9`. Source9 frozen; sole heavyworkload.

Read-only gate preparation found a concrete integration constraint in the prior
TMP-basetemp plan: original benchmark HTTP driver accepts source archives only
below its ownROOT/.scratch. OriginalRootpytest with/tmp/d9g9/p1 would violate that
guard. The earlier adapterdiff review5d5d0e2b is preserved and is insufficient
to establish runtime suitability. No such gate was run. Prepare the whole exact
Source9 gate in the ownedmirror with freshmirror/.scratch pytest leaves and all
actualsame-device webfixtures there, ownlocked env/frozennodeinstallation and
explicit pinned existing Caddy/certutil/browser inputs. NoSourceguard/testselection
changes; currentmirror fullpair continues. Remainingcapacity stillrequires actual
checks; preserveallhistory.

Pressure9 session66098 is active. Static mirror/declaration independentreview fb254775 PASS withallgeometry/resources/floors unchanged. Exact TMPpytest incompatibility receipt2075aada records originalfixturepathguard; wholemirror gate preparation additionally found realGit ancestry/index andpreservedagentdocs required by existingtests/UIartifactbuild. Prepare authentic localhistory/index andopaque separatelypinnedagentdocs afterpairdrain; Source1240 stays unchanged. No such gate orsourceguardweakening has occurred.

Pressure9 firstclass checkpoint interim `.scratch/dbj-009/pressure9-first-class-interim-1.json` SHA`1c4ce0f48d55d4f90054306341cf3754702715b2ae593925fa1a613c0c5b088a`: 100000serviceLibrary/0readerrors/227newnativecommits/707CAS/197importerunits/0importererrors; losslesshistorypackedafterquiescence. Nativefloorsmet inthisclassonly. Fullmatrixanddrainremainpending;notacceptance.

Pressure9 healthyservice4classinterim `.scratch/dbj-009/pressure9-healthy-service-interim-1.json` SHA`24885f40f85a5db2890a165db0462a2f54d288a2a46a61f3950a24e6ca859098`:actualrows`{"library":{"reads":100000,"errors":0,"importer_errors":[],"native_errors":[],"progress":227,"CAS":707,"seconds":228.850528636,"packed":true},"library_technical":{"reads":100000,"errors":0,"importer_errors":[],"native_errors":[],"progress":161,"CAS":719,"seconds":259.043554862,"packed":true},"detail":{"reads":100000,"errors":0,"importer_errors":[],"native_errors":[],"progress":155,"CAS":622,"seconds":164.683540559,"packed":true},"files":{"reads":100000,"errors":0,"importer_errors":["HFAPI005: local read index is unavailable or unsafe"],"native_errors":[],"progress":161,"CAS":677,"seconds":183.708152236,"packed":true}}`. Noacceptance:outage/HTTP/finalnativeproofs/drainstillpending.

Pressure9 knownacceptancefailure: healthyfiles importer HFAPI005, while400000healthyservice readsareerrorfree andall4writefloorsmet. Exactfirstfailure receipt `.scratch/dbj-009/pressure9-first-importer-failure-1.json` SHA`0f54d54081c385a5b1043c7e2bdf1aa059b3d33ea44978e146cfc1ef40fab315`,details`[{"completed_units":0,"diagnostic":"HFAPI005: local read index is unavailable or unsafe","index_metrics":{"active_readers":0,"oldest_reader_seconds":0.0,"queued_writes":0},"type":"ReadIndexError","wal_bytes":7782712,"wal_limit_bytes":67108864}]`. Memoryfootprintcorrection doesnotresolveallfailurepaths. Runcontinuesunchangedtosafelyfinishremainingmatrix/drain; noSourceedits/probes/competingheavywork. FullpairPASS/drill/gate remainrequiredafterconcreterepair.

Knownfailedpressure9 deliberately interrupted for bounded causal diagnosis after
preserving exact validcheckpoint. Receipt
`.scratch/dbj-009/pressure9-before-interrupt-checkpoint-1.json` SHA
`775c8ded5835a2347995c313dd09af59e90ce051bc73fe78831640c68048eeab`
binds296452513rawJSONbytes and an18667581byte gzipCOPY inOriginalRoot; source
artifact remains untouched. Sixcomplete100kserviceclasses/600000reads0errors;
importerHFAPI005 occurshealthyfiles andoutageLibrary/technical. Remainingservice
classes/HTTP/finalassessment are incomplete/notrun andcannotbeaccepted.

Exactnormalinterruptcommand exit0:
`rtk proxy systemctl --user kill --kill-whom=main --signal=SIGINT hfcache-dbj009-pressure-20261113-a9.service`.
MainPID3270072 was the exactownedfixturecontroller. The originalwindow/importer/
producerclosefinallypaths remain unchanged. Allprocesses/ownerdrainmustactually
beprovenbeforeanynewruntime; no forcedlockrelease/Sourceedits/provisioning yet.
This is a failed, deliberately stopped matrix, not an actual completedpressurepass.

Interruptedpressure9 actualdrain receipt `.scratch/dbj-009/pressure9-interrupted-drain-1.json` SHA`afdd8616e8af22dc76f0e7a376dc96a9e461581058f63914ecfbaff1c4618337`: controller3270072 andnativeproducer3270595 gone from/proc; originalcgroupremoved; currentUIDscan findsnoownedmirrorprocesses(excludesonlyreporter). Originalownerlockinode retainedandnonblockingexclusiveacquired/released. Actualproducerclosed event retained; numericproducerexitstatus UNKNOWN(notretained). Journal1219nativecommits/4852CAS; noSQLequalityclaimyet. Gzipcheckpoint roundtripSHAverified; all1240RootandmirrorSource9 bytes/modes/kindsstilldc99. Unitwrapper0 isnotbenchmarksuccess: actualretainedlog mainkilledSIGINT2,28min53.479s/2.1Gpeak/35min29.355sCPU. Finalassessment/HTTPabsent. Firstinline metadataattempt exited1 before lock/Source/SQL checks: parentreportershell argv containedmirrorliteral; externalreporter correctedthefalsepositive withoutbroadprocess exclusions. No priorownedprocessremains before nextqualification/diagnostic.

After actualdrain, WAL0/originalownerlockheld permitted immutable read-only SQLite reconciliation. Receipt `.scratch/dbj-009/pressure9-interrupted-durable-reconciliation-1.json` SHA`03310200edd807149bd2990643ba621db4ceb962589ba68a91d6dadac813c14f`:1219actualprogressSQLrows=journal,4852CASeditIDs/versionsallmatchdurableaudit/resource-versiondelta; actual4993024bytesownedprefixhashmatchesproducerclosed event. Jobneeds_attention/no terminal_at/no terminalresult; storedintentdigestsagree andauthoritymatchesoriginaldescriptor. OriginalfulladmittedintentJSONcomparisonwasnotseparatelyretained(noinventedequalityclaim).791MBDBSHA before/afterunchanged/WAL0; no fixtureDBwrites/productionaccess. Firstinline readonlyattempt exited1 because library_heads.repository_key is integer10001, not textpath; exactinspection then externalreporter correctedmetadataquery. Interruptedmatrixstillfailed.

Private decoder-free correction preparation follows stoppedpressure9, withnoRoot
Sourcechanges/adoption. Snapshot1proposal06ba1db0 narrows to2ownedhelper/testfiles.
ActualSource9codecRED1FAIL1.99s(session14843) proves completedhistoriesdecode at
checkpoint; candidate28purememorytestsPASS1.97s(session35730), receipt1087fe55.
NoDB/service/API/performanceworkloads. Peerfounda concrete nestedrecordnumeric/
mixed/collisionkeynormalization gap beforebroaderqualification/adoption. Snapshot2
mustpreserveSource9compactdump->loadsnormalization atprovenquiescentpacking ONLY,
thenstorecanonicalprettybytes; canonicalcheckpointwriter staysdecoderfree and
finishesfullpayloadbeforeopeningpriorartifact. PreserveSnapshot1/narrowresults
asexacthistoricalbytes; rerun newnestedkeyregressions aftersealedreview.

Freshprivatequalificationmirror `/tmp/d9df/r` usesSource9archive+only2candidate
files andownlockedPythonenv, becauseHome~423MBcannotfittheknown843MBrelevantsuite
andglobal/tmpbasetempviolatesexistingHTTPdriverguard. OriginalRootandcontrol
mirror `/tmp/d9s9/r` remainexactSource9. This isprivatequalification, notthe
blockedwholegateGit/Node/browserprovisioning; nobroadtestsornewfullpairrunyet.

Causaldiagnosticplanb1f1f2c6/telemetryff80dfc9/statictriage47a44555 areprivate
preparationonly: fresh10k/34filefixture,3borrowedactual100kclassarrays,realnative
READYpaused,originalfiles20ordinarywarmupsandoriginalcheckpoint,explicitstop
beforeanymeasuredwindow. Captureboundedunit/Future/decode/checkpointchronology
andactualnativeerrorcode(ifmapped) withoutSQLtrace/parameters/args/locals.
Originalhistory/heapage/nativeprefixarenotexactlyrecreated; negativesarenot
exoneration. Explicitlydistinguishfirstcopyfailure,laterunitfailure,noerror and
invaliddiagnostics. Rootreviewsactualrunner/tests beforeexclusiveexecution.
Noanotherfullpair untilqualifiedrepair/causal evidence; gate/drill/DBJ010pending.

PrivateSnapshot2 588fcff9/helper501d4559/testse0c6d35d restoresexactoldkey
normalizationonlyatquiescentpacking. Independentstaticreview a4f1df32 passes
all42otherdefinitions/moduleAST unchanged. Actualreference triad1f0c2bba:
Source9new6casesPASS2.91s(session65679); historicalSnapshot1same6FAIL3.33s
(session8740), actualnormalizationmismatches/refusals; correctedSnapshot234PASS
2.90s(session67032). ExistingSource9decoderRED1 andearlier28GREEN remainretained.

Newmirror `/tmp/d9df/r` ownlockedenv/origins90versionssameasRoot/0700owner
proven; oldcontrolmirrorandRoot1240dc99 unchanged. Broaderqualification actual
245PASS87.44s(session19524), receipt5e40fb03, onexact501d/e0c6. Explicit584types
0errors/30suppressed/82warnings(session37575) withfreshactualmodulegraph. Ruff
613firstattemptfails2SLF001same-module_encodedaccesses; exactfailuredb921cab
retained. Only2explainedinlineannotationsarebeingadded; ASTequivalence required
beforeapplyingpassed245/typesqualificationtofinalcomment-onlybytes. Rerunfailed
lintplusoutstandingformat/docs/diff, notunnecessarypassedtests. NoSourceRoot
adoption/performanceclaim/fullpair/Stage2acceptance yet.

Rootonepagecontractproposal f8cd265f/patch5ed9f462 isPROPOSEDONLY: preserve
quiescentJSONnormalization, directlyembedcanonicalarrayswithoutcheckpointdecode,
retainnamedinspectingsnapshots/actualencoded-bytecount, sameactiveimporter
paused-nativewarmupcheckpointandallfailures/guards/causalcaveat. Noheading/link
changesorADR/invariant/application/schema/worker/MCPchange. Staticalignment
fa76c396 passes; qualificationguide remainsSource9untilcontractfirstRootadoption.

Finalprivatequalification bc4c2f9a andRootindependentexactpackage/evidence binding
a9ff1c24 PASS.245/tests+584typesareattributedto501d/e0c6; finalhelper6191db51
has2explainednoqa/comments andfinaltestsc1c9aebc onlyformatterlayout, wholemodules
ASTidentical. Final613Ruff/format/docs225+35 andbothownedwhitespacechecksPASS.
Preservedstyle/formatfailures andfirst--no-indexrunnerhandlingmistake(exit1
meansdifferences, notwhitespace) areexplicitlyrecorded. Exactpackagec98302e2/
manifestf56b8321/private1240Source375a06c2; Root/control1240remainSource9dc99.
Allprivateprocesses/sessionsclosed. Noadoption/performance/uniquecauseclaim.

Prepared-onlyfuturehumanreview13 helper acd8c8e7/receiptc81825b3 remainsunexecuted
untilactualRootcontract-firstadoption+finalSourcefreeze/importreceipt. Itmust
verifyexact1guide+2ownedcodedeltas,42unchangeddefs/allapplication-runtime-schema-
worker-MCP-wirebytesidentity,13pages178anchors1014refs andpreservedpriorreviews.
OriginalSource9boundedcausaldiagnosticcode/observer/purememorytestpreparation
isnowthecriticalstep; actualrunmustwaititsqualifiedtransparentinstrumentation
andRootreview. Noanotherfullmatrix/drill/gateorDBJ010untilrequiredbarrierspass.

Chronologydiagnostic3fileRootreview foundandfixed2metadata-pathissues before
anyruntime: incomplete/notattemptedfirstcopy cannotbevalid; metadatafailure
mustnotreplaceapplicationresults/errors/cancellation. Independentreviewadded
aninvalidlatchbeforerecordererrorbookkeeping toavoidfalsevalidityiflogappend
itself fails. Code1/2snapshots/diffsarepreserved; no Source/appchanges.
Finalpreparedcode3receipt12f142a0/observerb9e49af3/runner5bb14099/testsbdfe882e
werefullyreadbyRootwithalldeltas. Exact17expectedpurememorytestsarenowapproved:
`rtk proxy env -u PYTHONPATH -u PYTEST_ADDOPTS /tmp/d9s9/r/.venv/bin/python -B -m pytest -q /home/tyler/Projects/hfcache/.scratch/dbj-009/importer-checkpoint-chronology-1/test_observer.py --basetemp /tmp/d9s9/r/.scratch/ict1`,cwd `/tmp/d9s9/r`.
Noactual10kdiagnosticlaunchedyet. Parentobserveragentownsunitruntime; pkdoes
readonlyfinaldelta. RequireactualunitsPASS/independentdeltaPASSthenRootlaunch
ONEboundedoriginalwriterdiagnosticbeforeSourceadoption/fullpairdecision.

Actualdiagnosticpureunits17PASS5.34s/session12546exit0 result a0f5efa1; finalindependentreview23a58779 closesallfindings. Rootprelaunch ONEoriginalwriterchronology declaration `.scratch/dbj-009/importer-checkpoint-chronology-1/diagnostic-attempt-1-declaration.json` SHA`95b1f28714765a82f4ace0265315b0b7756eac505ad030ea63a545921c37084a` beforefreshi9a. Exactargv`rtk proxy systemd-run --user --unit=hfcache-dbj009-importer-chronology-20261113-a1 --wait --pipe --property=CPUQuota=400% --property=MemoryMax=8G --property=AllowedCPUs=0-3 --property=RuntimeMaxSec=600s --property=TimeoutStopSec=30s --working-directory=/tmp/d9s9/r /usr/bin/env -u PYTHONPATH -u PYTEST_ADDOPTS /tmp/d9s9/r/.venv/bin/python -B /home/tyler/Projects/hfcache/.scratch/dbj-009/importer-checkpoint-chronology-1/run.py`. Log`/tmp/d9s9/r/.scratch/importer-chronology-a1.log`.4CPU8GiB/CPU0-3/outer600sbound; stopafteroriginalwarmupcheckpointbeforeanymeasured/native/CASwindow. No oldfailedDBmutation orSourceedits. Currentrootfs7065894912bytesfree/Home399470592bytes; no deletion/moves. Alloutcomes/limitsremainpredeclared, noacceptanceclaim.

Originalchronologydiagnostic actualrunning session10288/unit hfcache-dbj009-importer-chronology-20261113-a1. Rootownssoleheavyworkload; allSource/control/candidatecodefrozen.

ActualONEoriginalSource9chronology session10288 exits0,3min1.888s/1.7Gpeak. Result`/tmp/d9s9/r/.scratch/i9a/diagnostic.json` SHA`41d60448b3934e2f3a9a02ba0910df8c104b98f3f1006b815d76dda171f9e53b`; Rootresult/drainreceipt `.scratch/dbj-009/importer-checkpoint-chronology-1/diagnostic-attempt-1-result.json` SHA`a3639f2bc2920b8af57a59213f506a656704ac83c02ce647afa44d657474858e`. ValidFIRST_COPY_SUCCEEDED_LATER_UNIT_FAILED: firstoffset0copyPASS, lateroffset16->32 tenstatementsHFAPI005 atoriginal_writer1138explicitdeadlinecheckbeforeBEGIN. Warmupcheckpoint2158.306ms,3completedarraydecodes[343.964, 353.406, 351.162]ms; failingunitqueuewait326.362ms/dequeue-to-checkpoint777.88ms/SQLitecheckpoint0.067ms. Intervals overlap/notexclusiveCPU; exactoldfirstcopyfailurecauseunproved. AllguardsPASS,20errorfreewarmups,0native/CAS/byteswithactualemptyclosedhash; importerandownerstopped, producerexit0/PIDgone/cgroupremoved/originalflockinodeacquired-released/wrappersrestored/all1240Source9exact. NoSource/adoption/fullscaleclaim. Independentinterpretation precedesONEsamefreshgeometrycandidatecomparison.

Independentchronologyinterpretation4ee2a6f2 agreesexplicitlaterunitcallerbudget
refusal1138beforeBEGIN; writergap777.880ms includesonly1.761mswriterthreadCPU.
Rootlabelprecisionaddendum `.scratch/dbj-009/importer-checkpoint-chronology-1/Root-interpretation-label-addendum-1.json` SHA`7eac1a34fc3677bd5afca9467179a7685b96b894193030e146528126ebc32356` correctsearlier
`sqlite_checkpoint_ms`/prose:0.067402msisReadIndex._checkpoint GUARDspan, not
observednativeSQLitePRAGMAexecution/duration. Originalreceipt/rawdata remain
unchanged. OverlappingelapsedphasescannotbesummedasexclusiveCPU oruniquely
explainoldstage5firstcopyfailure. No newruntime inthiscorrection.

Rootreadcandidate2preparedfa53e03c/difff99c6ee8: ONLYROOT/OUT/labels/originguards/loadedSourcemap changed; observerb9e49exact17qualified. Prelaunchdeclaration `.scratch/dbj-009/importer-checkpoint-chronology-2/diagnostic-attempt-1-declaration.json` SHA`ccf0f2647e4c03c76d3357bc56f5652233fdf8087a559a85e8ab87d934dddb04` beforeONEfreshcandidateic2. Exactargv`rtk proxy systemd-run --user --unit=hfcache-dbj009-importer-chronology-20261113-a2 --wait --pipe --property=CPUQuota=400% --property=MemoryMax=8G --property=AllowedCPUs=0-3 --property=RuntimeMaxSec=600s --property=TimeoutStopSec=30s --working-directory=/tmp/d9df/r /usr/bin/env -u PYTHONPATH -u PYTEST_ADDOPTS /tmp/d9df/r/.venv/bin/python -B /home/tyler/Projects/hfcache/.scratch/dbj-009/importer-checkpoint-chronology-2/run.py`. Log`/tmp/d9df/r/.scratch/importer-chronology-a2.log`. Same10kx34/3actual100kborrowedarrays/20warmup/realpausednative/sentinelbeforemeasurement/4CPU8G0-3. Alloperations/unitSQL/deadlines unchanged; noRootSourceadoption/fullmatrix/causaluniqueness claim.

Candidatecomparisonactualrunning session19125/unit hfcache-dbj009-importer-chronology-20261113-a2; Rootsoleheavy, allcode/Source frozen.

Candidatecomparison19125exits0,3min1.673s/1.7Gpeak. `/tmp/d9df/r/.scratch/ic2/diagnostic.json` SHA`648cdf3a1ce3547cb92127c4a5a3c16e54127477d246893ce282b10dc7626dd8`; Rootresult/drain `.scratch/dbj-009/importer-checkpoint-chronology-2/diagnostic-attempt-1-result.json` SHA`a7846ebea550d13c6ef7e8cc0615dfdba12cd416f908f23e7e46848a66e41126`. ValidFIRST_COPY_SUCCEEDED_NO_RECORDED_ERROR;20errorfreewarmups/0importererrors/0decodes/checkpoint398.758ms versusoriginal2158.306ms/3decodes. Actualall3borrowed100karrayvalues equalafterbothserializedartifactsparsed. CANDIDATEattempted1copy/succeeded1; ORIGINALattempted2/succeeded1/laterfailed—thefastercheckpointendsbeforenext1sinterval. DoNOTclaimsamesecondcopywassuccessfullyexecutedduringcandidatecheckpoint. Allguards/zeroNativeCASbytes/frozenintent/needsattention/noinventedterminal/normalproducerexit0/PIDgone/cgroupremoved/ownerflocksameinode/wrappersrestoredand3SourceguardsPASS. NoSourceadoption/Rootacceptdecisionyet; independentinterpretationthencontractfirstdecision; formalnewfullmatrix/drill/gate/DBJ010remainrequired.

Rootaccepted boundedcomparisonforqualifiedfixturecorrectiononly (bde397f3),
thenadoptedONEperformanceguidefirstand2ownedhelper/testfiles. Import27434127
preservesall3preimages; allother1237Sourcepathsunchanged. Source10freeze1240
`bb43839a412a72e3edbc744e2d5d2fefd7f794806c23d8d5d8411841e061afed`,
manifest1fa8dae8/archive7816073a. Existingqualificationmirror `/tmp/d9df/r`
synchronizedONLYguideafterpreservedpreimage, all1240Root+mirrorbytes/modes/kinds
exact(bindingcf53989c); oldcontrolmirrorSource9andallhistoriesuntouched.
Humanreview13 16c17be4 PASS13pages178anchors1014refs30bash-n1TOML/no findings;
11priorofficialand5unverifiedexternallinksretained. Rootnormalpostimporttypes
19612exit0/0errors30supp80warnings; Ruffcheck/format1235PASS; docs11201exit0/225+35;
wire15034exit0/IRexact; diffcheck0. Privateexplicit584typeproof remainsdistinct.

FreshSource10fullpair declaredBEFOREbaselinein
`.scratch/dbj-009/fullscale-attempt-10-declaration.json` SHA`14cba6f6ae13bf16398a13325ba953d75105a5b335c55822f2c42c8b9658e132`.
RetainallSource9counts:baseline1000each;servicepressure100000each;HTTPpressure
24000Library/28000technical/32000detail/36000files; bothsourcephasesmatch.
10000repos34files20readers20warmups/4CPU8GiB/CPU0-3; allactualwritefloors
(150progress/75CAS),minimum6000reads/10s,20/10Hzceilings/2000/1000caps,HTTP
8SQL/4metadata defaults,200/100msp95and1.25outageratio unchanged. Freshsame
mirror/.scratch/b10,p10; actualcompletion/error/native/drain/sourceproof required.
NoanotherSourcechange/competingheavywork/adaptiveextension; failedhistoryretained.
Formalpair/actualoldwheel/strictgate/DBJ010 stillrequired; Stage2notaccepted.

Baseline10launchedsession2839/unit hfcache-dbj009-baseline-20261114-a10. Exactcommand`rtk proxy systemd-run --user --unit=hfcache-dbj009-baseline-20261114-a10 --wait --pipe --property=CPUQuota=400% --property=MemoryMax=8G --property=AllowedCPUs=0-3 --working-directory=/tmp/d9df/r /usr/bin/env -u PYTHONPATH -u PYTEST_ADDOPTS /tmp/d9df/r/.venv/bin/python -B /tmp/d9df/r/scripts/benchmark-indexed-reads.py --workspace .scratch/b10 --repositories 10000 --files 34 --readers 20 --samples 1000 --warmup 20`; log `.scratch/dbj-009/benchmark-baseline-attempt-10.log`. Sourcefrozen/nocompetingheavy. Humanreview13dispositions refreshd58b9788 preserveseveryoldrecordandexactpriorb684archive; current06bf0fe1 appendsreview13/guidepolicyonly.

Baseline10session2839 exits0 in5min8.456s/1Gpeak/4min16.667sCPU; actualresult `/tmp/d9df/r/.scratch/b10/results.json` SHA`2f772e58ae2b05a0983e865a36d174de0863a203b9f5005e76cf4f4ae4c65de1`; exactreview `.scratch/dbj-009/fullscale-baseline10-review-1.json` SHA`33f1037716fcfc71d573e872c13339cd48297a88522a2fa38a3593b5fa9bb5a3`.16classes16000reads0read/warmup/importererrors/allmeasuredchecks/fullscalepass; allpackedhistoryquiescence true/allrecordsretained; HTTPp95ms`{"http/baseline/library":73.73,"http/baseline/library_technical":74.02,"http/baseline/detail":50.21,"http/baseline/files":55.25,"http/source_blocked/library":62.16,"http/source_blocked/library_technical":83.88,"http/source_blocked/detail":49.35,"http/source_blocked/files":64.9}`. Actualcoldfailuresretainedindistinctdiagnostics, noterrorfreecoldclaim. All1240RootandmirrorSource10exact/allloadedpinsmatch; actualcgroupremoved/originalflockinodeacquired-released. Spacebeforepressure`{"/home/tyler/Projects/hfcache": 369631232, "/tmp/d9df/r": 4444483584}`; nohistorycleanup/moves. Freshpressure10muststillpass, notStage2acceptance.

Freshpressure10exactlaunch:
`rtk proxy systemd-run --user --unit=hfcache-dbj009-pressure-20261114-a10 --wait --pipe --property=CPUQuota=400% --property=MemoryMax=8G --property=AllowedCPUs=0-3 --working-directory=/tmp/d9df/r /usr/bin/env -u PYTHONPATH -u PYTEST_ADDOPTS /tmp/d9df/r/.venv/bin/python -B /tmp/d9df/r/scripts/benchmark-indexed-reads.py --workspace .scratch/p10 --repositories 10000 --files 34 --readers 20 --samples 24000 --warmup 20 --authority-pressure --service-workload-samples library=100000 --service-workload-samples library_technical=100000 --service-workload-samples detail=100000 --service-workload-samples files=100000 --http-workload-samples library=24000 --http-workload-samples library_technical=28000 --http-workload-samples detail=32000 --http-workload-samples files=36000`.
Log `.scratch/dbj-009/benchmark-pressure-attempt-10.log`; freshmirrorp10; allmaps
predeclared14cba6f6/sourcebb438 frozen, no competingheavy/Sourceedits. Gate/drill
stillblockedonactualcompletepressurePASS/nativeproofs/drain andpostpaircapacity.

Pressure10actualsession15058. PreparedSource10gate/drillbinding b0d18f38 and
independentreviewc570b1c6 PASSparameter-onlySource9→10rebinds, exactstrictflags/
testselection/paths/guardsretained. Allpreviousplans/code/failurespreserved.
Noactualprovision/Git/Node/browser/drill/gateaction; blockedcompletepairPASS/
actualnative+ownerdrain/postpaircapacity. Currentreadonlypreparationmakesno
spacefitguarantee andchangesnoproductSource.

Pressure10 firstLibrary100kclassinterim `.scratch/dbj-009/pressure10-first-class-interim-1.json` SHA`0846ec11cee00f192e58e49c795e67f79ab8faaa3abd21653959bebdb31091ad`: {"utc":"2026-11-14T00:29:44.878536+00:00","role":"Pressure10 first completed Library class only; no fullmatrix/acceptance","checkpoint_sha256":"1bac3185a677b6c2a9e28f1c79633a6135bfeed0e6eb3737a64907baa1b9eb62","reads":100000,"read_errors":0,"warmup_errors":[],"importer":{"units":198,"errors":[],"failure_details":[],"maximum_wal_bytes":67114832},"pressure":{"new_progress_sql_commits":227,"cas_commits":706,"measured_overlap_seconds":229.58065163,"errors":[]},"storage":{"boundary":"final_class_checkpoint_after_context_exit","encoded_bytes":36012148,"policy":"immutable_completed_json_bytes_v1","quiescence_proven":true,"state":"packed"},"scope":"Actual checkpoint read only; Source not rescanned during next measured window"}. Fullmatrix/nativefinaldrain stillpending; noacceptance.

Pressure10healthyservice4classinterim `.scratch/dbj-009/pressure10-healthy-service-interim-1.json` SHA`30c045745758b673a273b8cf67468b51b17135d2bef2bdd12a4448f1c46d4814`: actual`{"library":{"reads":100000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":227,"CAS":706,"seconds":229.58065163,"packed":true},"library_technical":{"reads":100000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":160,"CAS":711,"seconds":260.567377572,"packed":true},"detail":{"reads":100000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":154,"CAS":625,"seconds":165.813926347,"packed":true},"files":{"reads":100000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":160,"CAS":660,"seconds":186.022883512,"packed":true}}`; errorfree=True/floors=True. Outage/HTTP/fullmatrix/actualdrain pending; noacceptance.

Pressure10completedservice8classes/800kinterim `.scratch/dbj-009/pressure10-complete-service-interim-1.json` SHA`40ccb8572000238b5b4285b18c041db1f8c0560a8a764e9508ee86b73b093449`: actualrows`{"baseline/library":{"reads":100000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":227,"CAS":706,"seconds":229.58065163,"packed":true},"baseline/library_technical":{"reads":100000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":160,"CAS":711,"seconds":260.567377572,"packed":true},"baseline/detail":{"reads":100000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":154,"CAS":625,"seconds":165.813926347,"packed":true},"baseline/files":{"reads":100000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":160,"CAS":660,"seconds":186.022883512,"packed":true},"source_blocked/library":{"reads":100000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":156,"CAS":704,"seconds":232.855889344,"packed":true},"source_blocked/library_technical":{"reads":100000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":157,"CAS":718,"seconds":262.340678587,"packed":true},"source_blocked/detail":{"reads":100000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":153,"CAS":621,"seconds":166.989514705,"packed":true},"source_blocked/files":{"reads":100000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":157,"CAS":659,"seconds":186.431022058,"packed":true}}`; errorfree=True/allfloors=True; actualserviceproducer lifecycle`{"closed":null,"producer_exit_code":null,"native_progress_rows":null,"observed_new_progress_commits":null,"cas_commits":null,"resource_version_delta":null,"audit_delta":null,"actual_owned_byte_proof":null,"frozen_intent_unchanged":null,"no_invented_terminal_outcome":null,"state":null,"errors":null}`. HTTP/finalcompleteassessment/outercgroupdrainstillpending; notfullStage2acceptance.

Pressure10healthyHTTP4classinterim `.scratch/dbj-009/pressure10-healthy-HTTP-interim-1.json` SHA`d6b222dcfc6e2c2a5a9936706774cc2d91db6e2532e3e0e7da9f510328e1c2d1`: actualrows`{"library":{"reads":24000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":303,"CAS":619,"seconds":124.642260415,"server_p95_ms":79.92903504054993},"library_technical":{"reads":28000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":305,"CAS":763,"seconds":166.851136266,"server_p95_ms":93.00572704523802},"detail":{"reads":32000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":311,"CAS":704,"seconds":130.366810092,"server_p95_ms":62.777993036434054},"files":{"reads":36000,"errors":0,"warmup_errors":[],"importer_errors":[],"native_errors":[],"progress":342,"CAS":844,"seconds":165.646432346,"server_p95_ms":72.2034900682047}}`; errorfree=True/writefloors=True. InitialmetadatareaderfailedExtraData afterwrongfollowing-keyassumption; noresultclaim/mutation. Corrected exactHTTProot-close reader parsePASS withoutservice800kgraph. Outage/finalassessment/drainstillpending; noacceptance.

Pressure10actualsession15058 exits0 in56min14.743s/3.7Gpeak/1h10min10.850sCPU.
Exactresult `/tmp/d9df/r/.scratch/p10/results.json` SHA`88a49c4888296588f215d3a24e5df7ef93312ee6586b35569259888fd5c1ae8b`;
Rootcompleteverification `.scratch/dbj-009/fullscale-pressure10-review-1.json`
SHA`290b86911cb428f081757d73e02d008f4f5263f3c35d08961996893e66f1a857`. ALL16classes/1040000reads/0read,warmup,importer,nativeerrors;
allmeasuredchecks/fullscalepass; eachactualcountmatchespredeclaration; each
actualwindow>=150nativeSQLcommits/>=75CAS/>=10s. HTTPp95ms`{"http/baseline/library":79.93,"http/baseline/library_technical":93.01,"http/baseline/detail":62.78,"http/baseline/files":72.2,"http/source_blocked/library":84.0,"http/source_blocked/library_technical":92.13,"http/source_blocked/detail":62.62,"http/source_blocked/files":74.81}`. Bothnative
producerlifecycle/count/version/audit/actualpositiveownedbytehash/frozenintent/
noinventedterminalproofsPASS; bothproducerPIDsabsent/exit0,originalcgroupremoved,
bothoriginalflockinodesnonblockingacq-release. All1240Root+mirrorSource10exact
andallloadedSourcepinsmatch. Actualendspace`{"/home/tyler/Projects/hfcache": 365875200, "/tmp/d9df/r": 1815891968}`. Freshpair10nowPASS,
butrequiredactualold008wheel/strictgate/DBJ010 remainunperformed, noStage2
acceptanceorinstalled/NFS/historicaluniquecause claim.

ActualcurrentSource10accepted008wheelmanualdrill launchedsession92340,
launch7ea84f3e/fresh `/tmp/d9df/r/.scratch/c10`; actualwheel4e4990rehashed
matching957434byteacceptedartifact. Exactpreparedcommand850b0ea1 invokedfrom
mirrorwithenv-uPYTHONPATH/uPYTEST_ADDOPTS andactual--wheel/--wheel-sha256; log
`/tmp/d9df/r/.scratch/old008-wheel-drill-c10.log`. Strictgatedefaultcurrentwheel
doesnotreplacethisoldbinarycheck. Nootherheavywork.

Concretepostpaircapacity1815891968bytes cannotcoverknownsupport~1.07GBplus
245-testsubset843MB, letalonefullgate; Source10provisioningnotstarted. Agents
assessnarrowlocalXFSbyte/inode-preservingCOW/blockdedupeonstoppedownedfixtures
andnewsmallprooftestplan; no filesystemmutation/probe/deletion/moveauthorized
yet. This isownedfixturestorageonly, notNAS/mount/security/production work.
Allrawhistory/locks/uncertainoutcomesremainpreserved. Requiredgateunperformed
withconcretecapacityprerequisite; Stage2notaccepted/010stillunread.

Actualoldaccepted008wheel currentSource10 manualdrill92340 exits0; result
`.scratch/dbj-009/oldwheel-drill-source10-result-1.json` SHA`50f9b919d37637ab6c1bc0f1322e75e3d98e22592953c11e6a23da063e57aac8`.
Bothrootand/management profilescomplete7actuallegacyCLI/scheduledobservers
plus3actualoldwheelstartupshims each; all20actualprocessesjoined/PIDsabsent/
noforcedcleanup/modulesfromactual4e4990wheel. All3startupsperprofile refuse
HFAPI023; selected+heldinstallerrefusalsdo notcallmanager/create_target/change
marker; knownoriginals/retainedunknownhistoryunchanged, legacyPOSTs503, explicit
newV2jobaccepted, downgradehold/schedulesdisabled. ActualAPI/DBownersstopped
withoutforcedkill/errors; all1240RootmirrorSource10exactafter. EmptyCLIstdout
logisexpected: eachjourneywritesretainedresult.json. Noinstalled/production
acceptance. Gatecapacitystillrequiresresolution; strictgateandDBJ010pending.

Tiny new-file-only FIDEDUPERANGE/COW probe exactpeer0000f3ad passed; Root ran
`rtk proxy /tmp/d9df/r/.venv/bin/python -B /home/tyler/Projects/hfcache/.scratch/dbj-009/fidedupe-probe-1/run.py` from `/tmp/d9df/r`, exit0/0.459s.
Rawresult `/tmp/d9df/r/.scratch/fidedupe-probe-1/result.json` SHA`ebe2113aaa4ae5c763df95ae95d2871562f237f69066c776aac72e7df1788be3`; Rootreview SHA`fdba4fa73af39bbab31a81cebfe5065f04b37276340fc2c34fcd646716689173`. All9nativeioctlreturns0; negativeDIFFERS/0bytes;8positiveSAME/exact1MiB; fullhash/bidirectionalCOW/originalinodes/both1240Source10checksPASS, actualmountfree+8388608bytes. Only2new8MiBfiles touched and retained. No existingDBread/lock/dedupe or gatefit claim. Separate boundedread-only stoppedfixturematching plan pending.

Read-only DB matching attempt1 actual exact`rtk proxy /home/tyler/Projects/hfcache/.venv/bin/python -I -S -B /home/tyler/Projects/hfcache/.scratch/dbj-009/db-matching-estimate-1/run.py` fromOriginalRoot exits1/0.254s BEFOREoutputdirectory/ownerlocks/DBreads: processguard refused4unreadablecurrentUIDrecords; noownedprocessmatch. Failure receipt SHA`26a810af1564eb05365639b3b8656327d4f4a7ed09f53d6ac55507b476dce8c2`; allv1bytesretained. Boundedmetadata07177d48 identifies systemd/sd-pam/twoSSHsessionprocesses with readablecmdline(noownedmirrorprefix) butprotectedcwd/exe. No hostsecurity/process change; nextguardmustbind exactPID/starttime/UID/comm/cmdlineSHA/cgroup for those4only andrefuseallotherunknowns. Gate remainsunrun.

Corrected read-only estimatev2 exactpeer9baa12fe and Rootreview ofwholev1→v2delta: exact4PID/starttime/UIDtuple/comm/cmdlineSHA/cgroup classification only; nootherdenialsignored. Actual `rtk proxy /home/tyler/Projects/hfcache/.venv/bin/python -I -S -B /home/tyler/Projects/hfcache/.scratch/dbj-009/db-matching-estimate-1/run-v2.py` fromOriginalRoot session85880 exits0,12.406s/24612KiBpeak. Rawresult1e52d011/Rootreview`238c6a3608a1a7d81fff0c7845269ccc28fbac95b6b8a5226807811f0707ede1`: all7completeDBSHA/componentidentities unchanged across11329929216bytesread; alloriginalownerlocksheldthroughfinalchecks thenclosed/noerrors; all3Source/runtime/currentstop proofsPASS.604crossfilegroups/3385851904bytesLOGICALpotential only. Noactualreclamation/gatefit claim; separatelyreviewednativecompareplan next.

Separately reviewed native compare-share exact697f00b6/plan5229e195/peer0155b7d9 actual Root launch `rtk proxy /home/tyler/Projects/hfcache/.venv/bin/python -I -S -B /home/tyler/Projects/hfcache/.scratch/dbj-009/fixture-dedupe-1/run.py 1e52d011725a01de938832fc83d15c2448d03e31a702e972f8fa737d8b4cb02a` fromOriginalRoot session93410 exits0. Rawresult0b665973/Rootreview`ff7dcbeebae5fca35085a5925cb6739abbd32a0b531ada636561c3f49d0c750d`: all3229calls return0/SAME/exact1MiB; all7completeDBSHA/originalinode,mtime,sidecaridentities unchanged; onlyDBctime allowance recorded; all3Sources/runtime/currentstop/fullownerlocklifecycle proofsPASS/noverificationorcloseerrors. Allfiles/logicalbytes/historyretained. Actualmountavailable1771155456→5154525184 (delta3383369728; mount-wide caveat); nativebytes3385851904 notphysicaldelta. Physicalsharing/occupancy changed AFTER recordedbenchmarks, no newperformanceclaim. Current~5.15GB coversknown1.07GBsupport+843MBsubsetwithheadroom; fullgatepeak remainsunknown. Rootauthorizesexactb6e7provisioning next, thenactualpostprovisioncapacityreview/unchangedstrictgate; no cleanup/moves/prod/NAS/mount/security change.

Wholemirrorprovisionfirstsession39290 exits1 atpnpm --offline --frozen-lockfile: newrootFSstore lackedReact18.3.1tarball; authenticGit/opaqueagentcopy/ordinarybrowsercopy alreadycomplete. Allfailedlogs/failure retained. Exactresume9ae506ac/peer60605e93 reusesb6definitions and verifiesallpreservedSource/support; rerunsONLYnormalpnpm install --frozen-lockfile withlockedregistrydownloads, noofflineflag/newdependency/lockfile change. Session18568 exits0; provisionreceipt90d45144 passesSources1240/authenticGit/ancestors/noalternates/ownPython+Node+ordinarybrowser/tools/opaqueagents, actualfree4084105216.

Actualunchangedstrictgate10 launchedsession67898 via Source10runner58f852da/label10/provision90d45144 from `/tmp/d9df/r`; exact`rtk proxy scripts/check.sh --require-web --with-build` logged `/tmp/d9df/r/.scratch/dbj009gate10/package-gate-attempt-10.log`. Launchreceipt`b4a37424d9cd53ad0b8532e56fcfe6af18af7005e1c8f4f5ffea74c72d7fea91`. BothSource1240bb438 pinsactualstart; freshROOT/.scratch/g10/p1 (p2laterbuild) onlyoriginalexactpytestargv receivesbasetemp; no testselection/limit/Source changes. Initiallock/sync/wire/format1235/lint/types0errors30supp80warnings/docs225+35 pass; fullbackendpytest running. Actualpeakunknown, monitorcapacity; no finalgate/Stage2acceptance yet. Allhistoryretained.

Strictgate10 actualfivefailures in `tests/unit/test_indexed_client.py`: oneindexedJSON/humanfreshnessjourney+fourlate-sensitive-observationpermutations, allCliRunner RuntimeError("daemon logging is configured at startup; requests cannot reconfigure it"). RootnormalSIGINT ONLYexactownedpytest3311780 withg10/p1 afterknownfailures; noforcedkill/Sourceedits. Actualsummary5FAILED/6669PASSED/52deselected1433.51s, KeyboardInterrupt/exit2; remainingbackend/web/build phases NOTRUN, noacceptance. Result12026a3c/log18435be8 retainall1240Root+mirrorSource10exact/opaqueagents/ownbrowser/toolsunchanged; onlyp1exists as expectedfailedfirstphase. Failure review`49e1466c0fbc293dfe7757dab567ecab5335371a424190066fb906a72b551486`; actualpoststop a25f8114 provespytestgone/noownedmirrorprocesses/retainedunitscgroupsabsent. Allfailedlogs/sourcearchives/g10p1 retained. Root+2read-onlyRCA lanes investigate loggingguard/test-order lifecycle, nofixorSourcechange yet.

LoggingRCA confirms intendedINV006/ADR111 daemonstartupguard is unchangedandcorrect. NewrealHTTPbenchmark/pressure producer testmodules lack existingper-test loggingisolation; completedAPIlifespan leavesprocessdaemonlatch, laterCliRunnercorrectlyrefusesreconfigure. Source10 deterministicorderedrealHTTPcase→indexedCLIcase session86221 exits1 with1FAILED/1PASSED15.49s, sameRuntimeError. Rootrecordscontract/noimpactdecisionbeforeedit in `.scratch/dbj-009/logging-isolation-fix-1/Root-decision-before-edit.json`; preserve4Root/mirrorpreimages. FixONLYtwo producer testmodules byimportingestablishedsharedisolate_loggingautousefixture (resetbefore/after, restoreUvicornlevels); noapp/helper/logger/CLI/schema/dependency/guard change orhuman/ADR/invariantchange. Currenthuman13pages retainedexact/review13; focusedordered/broadtest+loggingguardwitness thennewcurrentstrictgate required.

RootfixONLYtwoestablishedautousefixtureimports nowSource11/1240 `3cd35bd2b6d8f67ac8792db9db01edfa446ce494f0e126a76c995a128019b044`, manifest8ea467eb/archive110d06dc/exact2TESTdelta f779b662 (allother1238rowsidentical, inclapplication/benchmarkhelper/humancontracts). Existing Source10fullpair/actualold008wheel/human13 remainexactexecution/humanbyteproofs; do notrelabelfailedgate10successful orrerunmeasurementclaims. Focused orderedmodule suite actual75719: benchmark+pressure+indexedCLI+explicitdaemonloggingguard,277PASSED84.75s; log `/tmp/d9df/r/.scratch/logging-isolation-focused-1.log`; review`15f2f18e388c8ec2a5cddb8da45cb796a5a9da9e1a24feea36fcefa1f26e68a3`. Ruffcheck/format2filespass; all1240Root+mirrorSource11exactafter. Originalguardstilltested/refuseswithinrequests; noappchange. FullSource11strictgaterequired. Retainedgate10p1 reducesrootfree~1.9GB; boundedmetadataonlyownedp1inventory assessinglogicalbyte/inode-preservingcapacity, no deletion/moves/DBbody/nativeoperationyet.

Source11reuse-onlysupport packet94580995 independentlyreviewed39596b98: exactold5supportfunctionASTs/mainremoved, changedSource11bindings/labelsONLY, strictflags/exact2pytestadapterunchanged. Rootreadallbinder/diffs; actualbinder75300 exits0, newreuseadf6780d (Rootreview`df7572f10b560d1ba9dc961910a48273f54af34383c5bcc9a002d918ddf0ada6`) verifiesexistingauthenticGit/ancestors/ownPython+Node+ordinarybrowser/tools/opaqueagenttree andall1240Root+mirrorSource11before/after. Old90dreceipt/failedgate10 untouched, no reclone/copy/install. Freshgate11OUTcreatedonlyforreceipt; g11p1/p2notcreated/no gateyet. ActualRootFS1001791488freeafterretainedg10p1+focusedlg1; mandatoryfullreruncapacityblocked. Metadataonlyp1inventory3dcde6ea finds2.02GBallocated, eleven65.536MB native-ownedmeasuredbytefiles (720.896MBlogical total, noactualsharingproof). TwoPREP-only lanes: 4KiBextraDBmatchingonexisting7withpostnativehashes/locks and native-bytefamilymatchingonexactg10p1/lg1; noDBbody/nativeaction yet, no history deletion/moves.

Source11lean4KiBread-onlyestimatev3 exact622f17c5/guard68ef/input2fc4997a/plan70e36597/peer294e3c65 Rootactual89066exit0. Rawresult `adc7b72066886fd482b327a6b8fb3b86cf65a3bb04923586f6be6fddd636f2d8` at `/tmp/d9df/r/.scratch/db-page-matching-estimate-1/result.json`; Rootreview`aaee3f6ff9c025057bca24db1fac6e0d532e10bd60ae673372155d03f698f967`. Exactly11329929216DBbytesread; all7completeSHA/postnativecomponentmetadata unchanged; all3Source/runtime/currentstop/heldoriginalownerlocks/closednoerror proofsPASS, peak64328KiB. Excludesprior3385851904shared-destbytes; scores556424pages, proposes36283coalescednewranges/1157644288LOGICALadditionalbytes only. No newnativeaction oractualreclamation/gatefitclaim; separate4Knativeplanpreparednext, allhistorypreserved.

Separatelyreviewed4KiBnative9067ab1a/planf1b7ff52/peerc618ee7a Rootactual90850exits0. Exactargv `rtk proxy /home/tyler/Projects/hfcache/.venv/bin/python -I -S -B /home/tyler/Projects/hfcache/.scratch/dbj-009/fixture-page-dedupe-1/run.py adc7b72066886fd482b327a6b8fb3b86cf65a3bb04923586f6be6fddd636f2d8` fromOriginalRoot. Rawresult `4993afe5ac673df796013ef15e885b1a5b58a9e7ccc8d6f84238dab020ca05ed`; Rootreview`88689ca47bb9ae0b9ec8c1c7693cabddfd74a3156a47e3fb113633bc26149240`: all36283nativecalls0/SAME/exactrequestedlength, all7completeDBSHA/originalinode,mtime,sidecarproofspreserved, onlyDBctime allowance recorded; all3Source/runtime/currentstop/heldlocks/finalcloseproofsPASS/noerrors. Nativebytes1157644288; actualmountfree1000456192→2076917760 (delta1076461568, mount-widecaveat). Allfiles/historyretained/noSQL/Sourcechanges; notfullgatefitclaim. Extra25native-ownedbytefilefamily metadata+plan pendingbeforestrictgatecapacityrelease.

Exact25native-ownedbytefilematching43a5a5c5/inputbf95923c/inventory05f0e35c/plan8d8259f9/peer99d9531e Rootactual17737exits0. Command `rtk proxy /home/tyler/Projects/hfcache/.venv/bin/python -I -S -B /home/tyler/Projects/hfcache/.scratch/dbj-009/native-byte-match-1/run.py` fromOriginalRoot. Rawresult`2fd67f3c9c4ca8630f2782ce7b47dcbf621cb0a5a1be2c34e0724317415255f0`/Rootreview`d067d895713786730739b3b95e58240020a1a45e538f45a6562218a81876ac7f`: all25wholeSHA/fullmetadataunchanged across2896756736bodybytes,25originalparentownerlocks heldthroughSource11/currentstop/runtimechecks thenclosed/noerrors; no DB/WAL/SHM opened. Reports1429209088LOGICALcross-filepotential (samecanonicalsourcefilelocationswillbeskippedinactualnativeplan), no actualsaving/gatefitclaim. AlloldSource/failedgate/recoveryhistoryretained; separate1MiB-nativebyteplan next.

Final25nativebytefamily10212f33/plan776baa58/peerbd5d881a Rootactual66644exits0. Exactargv `rtk proxy /home/tyler/Projects/hfcache/.venv/bin/python -I -S -B /home/tyler/Projects/hfcache/.scratch/dbj-009/native-byte-share-1/run.py 2fd67f3c9c4ca8630f2782ce7b47dcbf621cb0a5a1be2c34e0724317415255f0` fromOriginalRoot. Rawresult`1e778f90e2f422fa159f94dd956d14abefddfda25910953b0d6dac54c312b87f`; Rootreview`7b8dbbb29f5988f8ed711f070c8231be2621a90c1a8750096086977efa847e2a`: all1308calls0/SAME/full1MiB;55same-sourcefilelocationsskipped, all25wholeSHA/fixedfilemetadata/25originalparentlocks preserved; onlytargetctimeallowance. Source11/runtime/currentstop/heldlocksthroughfinalverification+closednoerrorsPASS. No DB/WAL/SHMopen/SQL/Sourcechange/deletion/moves. Actualmountfree2058874880→3429502976 (delta1370628096, mount-widecaveat), actualnow3428167680. Nativebytes1371537408notphysicaldelta. Existingverifiedsupportadf678alreadyprovisioned; Rootreleasesfreshunchangedstrictgate11 withcurrentSource11frozen andactualcapacitymonitoring, completepeakunknownuntilrun. Allfailedg10/lg1/legacy/recoveryhistoryretained, Stage2notaccepted.

ActualfreshSource11strictgate11 launched28508: exactunchanged`rtk proxy scripts/check.sh --require-web --with-build` via bb87391d Source11runner label11/adf678supportreuse from `/tmp/d9df/r`. Launchreceipt`80ec7dc919edb3e7d2328e50f8d9ac38195ea4c047add1b5787b517426fee85e`; log `/tmp/d9df/r/.scratch/dbj009gate11/package-gate-attempt-11.log`, freshROOT/.scratch/g11/p1,p2, alloldfailedg10/lg1filesretained. Actualcapacityrelease7b8dbbb2/free3428167680; fullpeakunknown, monitoractualfree. Initiallock/sync/wire/format/lint/types/docs pass; fullbackend13731selected/13783collected/52defaultdeselected running. All1240Source3cd35 frozen, only2producerfixtureimports differfromSource10 (runtime/benchmarkhelper/humanbytes unchanged). No currentgate/UI/wheel/Stage2acceptanceclaim; no competingheavy/Sourcechanges.

Strictgate11 actualCOMPLETEbackendsummary13689PASSED/42FAILED/52deselected2732.07s (all13731selectedran). RootnormalSIGINTonlyownedpytest3335357 coincidedwithbackendcompletion; wrapper130, notacceptance.5TTY+37UI failures arecorrectproductionprotectedancestryrefusals becausewholemirrorRootunder/tmp1777. RCA1231a476 andfeasibilityb6ff69ab: neitherTTYfactorynorweb_ui.make_profile hasexistingprotectedparentoverride; TMPDIR/basetemp/browserruntime-parentdonotrelocateassets. UI/TTYpermitprotectedtmpfs, SQLiteexplicitlyforbidsRAMbacking. Upcomingindexed/databasebuilt-uicopiesunderROOT/tmpwouldalsorefuse; needtest-onlyseparateprotectedassetparent, notproductguardweakening. SomepassingnegativeUItests mayrefuseearly, soWHOLEaffectedmodules rerunrequired. Laterbuild/3wheelprofiles/web/all5realAPIUIfixtures/buildsmoke NOTRUN. Finalresult8041f6e7/log70db60b2 preservesall1240Root+mirrorSource11andownsupportexact. Failure review`048f6d3814c18dac0483deebe0f8b8c4fda1bb70adb7903e3449790594880e6d`; actualpoststop35a076e1 provespytestgone/noownedmirrorprocesses. Allfailedg11p1files/archives/logs retained. Root+2lanesPREPtest-onlyprotectedparent remedy beforecontractfirstadoption; thirdlaneMETADATAONLYsafeSQLitecandidateinventoryexactg10p1/lg1/g11p1 foradditionalinplaceCOWcapacity, no deletion/moves/newbodyIO/nativeactions yet. Stage2notaccepted/010unread.

AlternativeprotectedOriginalRootroute: exactHomeXFSmetadata3b831d83/reflink1 finds11WAL0benchmarkcorpora8,515,002,368B; excludebaseline4/pressure1 nonzeroWALandmissingexact sizing8. No content/savingsclaimyet. TinyHomeprobe875eaa9c/planea2d2c3d/peerbcbdf95e preserves0e518algorithm, onlySource11/Homebindings+capturetuple; Rootexclusivelycreatesfresh0700 `.scratch/fidedupe-home-1` (existing0755dirsunchanged), executesprobeRootPython-I-S-B, exit0/0.355s. Actualnew-file-onlyreport`ebf3f680ce3c2cdb20657e01f17cb1bc15ecb37fe5b0b41f3e9e26edd632ee7a`/Rootreview`cf8e6f54f7ca2371ea03817c46ba27ee0ab3a9b8a40554aef2a7b086023ab566`:9returns0/negativeDIFFERS0bytes/eightpositive1MiB/fullhash/bidirectionalCOW/originalinodes/Source11bothrootsPASS, observedmountfree+8388608B. Only2fresh8MiBfilesretained, noexistingDBreads/locks/nativeaction. Homecoarsematching+separatenativeaction next; hopedfreeheadroomforUNCHANGEDOriginalRoottrustedfullgate, notsavingsclaim. Proposedprotected-fixture-parentSource12packets remainignoredUNADOPTED; allSource11runtime/humanbytesfixed. OriginalRootbrowserheadlessaliaseligibilityaf4927b1 passesstaticexistingguards; actualbrowserlaunchstillrequired. No archives/locks/historydeleted/moved.

Home11coarseestimatev1 actualexit1/0.116s beforeOUT/locks/DBreads becauseknownpressure8unitretainsFAILED/exit1 (MainPID0/emptyControlGroup/exactcgroupabsent). Root-unit-preflight-failure-1.json preservesactualstatus. Minimalv2guardcc6a67d5 acceptsFAILEDorinactiveONLYwithallzeroPID/absentgroup/knownPID/prefixscan/ownerlockfences, runnerdfad196a bindingonly, plan66b13b70/peera67a1cdd; no reset-failed/relabel/suppression. ActualRoot57967exit0, 18.009058448s, all11wholeSHA/fullmetadata unchanged across17030004736bytes; alloriginalownerlocks heldthroughall3Source/runtime/currentprocess/failedunitstoppedproof thenclosednoerrors. Rawresult`e282e7a8243ccdb093706bc93552e340134e89362f680b66e38f1477eec55c64`/Rootreview`203d06404dfa3dbda43d1e17744ed1bd44c6cb13e74b35383e8e87a6dad47d15`; 586groups/5696913408LOGICALpotential only, nativecomparison/actualheadroom pending. ExcludednonzeroWALhistoriesuntouched. ActualOriginalRootgate12READONLYsupportpreflight56395exit0 e6e17a30 verifies90lockeddeps/Git/knownbrowseraliasnormalizedbytes/both1240Source11; gate12static8820391e passes. NoSource12patchadoption, nofullgateyet; normaltrustedOriginalRootroutepreferredifactualHomefreequalified.

Home11native1175e104/plan13886dbf/peer513585fc Rootexclusivelycreates0700 `.scratch/home-db-share-1` (existing0755unchanged), exactRootPython-I-S-B runnerwithactuale282estimateargv. Actual9417exit0. Rawresult`85a51825ff903bc8d9dc42ee7a405ee956d2afb0623b74f52b55977a7a469570`/Rootreview`186db5a7409fd3a94e4aebcc5b9438b5532d43c87687114fc735d30f7ff6ab11`: all5433calls0/SAME/exact1MiB/0samesourcefileskips; all11wholeDBSHA/mTime,inode,mode,UID/GID,nlink,path andsidecar/originalownerlock/ancestor metadata preserved; onlyDBctimeallowance. All3Source/runtime/currentprocess/retainedFAILEDunitstoppedproof+closednoerrorsPASS. ActualHomeavailable302170112→5994106880 (observeddelta5691936768, mount-widecaveat), actualpostreport5990768640; native5696913408notphysicaldelta. NonzeroWALexclusions/allotherdatauntouched, ALLrawfiles/bytes/inodes/historyretained/noSQL/deletion/moves/Sourceorproductguardchanges. RootcapacityreleasesOriginalRootnormalprotectedgate12: preparedfe178731/f203341f/peer8820391e+actualpreflighte6e17a30, Source11still1240/3cd35 frozen; noSource12fixturepatchesadopted. Fullgatepeak/outcomeunclaimed; allphasesstillrequired.

ActualOriginalRootprotectedstrictgate12 launched44927 withfe178731/f203341f/peer8820391e, preflighte6e17a30 andcapacitypreservationrelease186db5a7. Exact`rtk proxy scripts/check.sh --require-web --with-build`, freshOriginalRoot/.scratch/g12/p1,p2, no testselection/flag/guardweakening/globalTMPDIR/Source12fixturechanges. Launchreceipt`a46bae569e4fa20640ea0df38607f5e23ba806da2490fd1a5da0f60ac8cf7119`; log `.scratch/dbj009gate12/package-gate-attempt-12.log`; realoriginalGit/own90Python+Node/toolpins/knownexactbrowseraliasregularclosure beforeafter, mutablecanonicalagentrecordsactualPrimaryandexcludedasdeclaredSource11. All1240Root+mirrorSource11actualstart/RootCodefrozen; initiallock/sync/wireIR/format1235/lint/types0errors30supp80warnings/docs225+35PASS; backend13731selected/13783collected/52defaultdeselectedrunning. Home5990768640freeatrelease, monitoractualfullpeak. Allpriorrawfixtures/sourceproofs/failedattempts/inodesretained. No acceptance/currentweborwheelpassclaim;010unread.

OriginalRootgate12actualfirstauthority-pressuretest FAILED: measured.error_count4!=0 (1200reads/4readers/warmup2/progress+CAS.002 unchanged). Remaining21pressuremodulecases/31indexedCLIcasespassedbeforeRootnormalSIGINTexactpytest3370098 tocollectknownfailure; summary1FAILED/6618PASSED/52deselected1381.43s, exit2. Remainderbackend/build/web/3wheel/5realUI/buildsmokeNOTRUN. Final1f817356/log260df47d/supporteb361dc3before=after: all1240Root+mirrorSource11/ownOriginalRootenvironment/browseraliasclosureunchanged. Failure review`9ef789bced3acd54b3fcee3e569541c7f438d39d93314385e0d75a227ac57af5`; poststop285bec31 provespytest3370098+producer3381944absent/noCurrentg12processes. NativeRCA263f9f67 actualsmalljournals: overlappingreportHFAPI0051595.612ms/CASsaveHFAPI0051551.985ms; seq4workerIPC HFAPI016; CASproducerfailed/incompletepressure.17nativejournalacks/5CASacks notdurableDBcounts, closed69,632byteprefixSHA retained, numericproducerexitnotretained. Fourreadererrorsnotretainedbecausetestassertprecedesitsartifactwrite; no GC/SQL/registryrootcauseinferred. Root+readonlylanesprepareignoredsanitizedonecasecapture preservingrates/budgets/floors/Sourcetoestablishcause. Allrawfailedg12filesretained, noSourcechanges/Source12fixturepatches/Stage2acceptance/010read.

Ignoredsinglecasecapture88c22e20/plandc3c420c Rootactual17682passes1test5.31s/VALIDnegative0errors1200reads, unchanged1200/4/warmup2 andpressure.002; observerafterreaderjoin/beforeassert capturesONLYclasses/HFcodes/errorrowtimings/scalars, sameargs/resultobject, restored; allSource11bothrootsexact. Review52e02b77, output `.scratch/ipc-read-diagnostic-r1`. Rootcopy232937ab changesONLYfreshpaths+addsDIRECTLYpreceding17caseindexed_apimodulebeforetarget. Actual87100passes18tests21.36s, target0errors1200reads/validobserver/allSourceexact; review`ffca197eda386579482e4ef6d478418d2cb3436fc0d75ba154ce869ff66260d5` outputr2. Bothnegative—notfullsuite/uniquecause/acceptanceproof. Independent41bf1da9: globalautouseconftestclearsregisteredsecretsbeforeaftereverytest, no staticregistrygrowth/retainedowner/GCcausalityevidence. Nextoneboundedfullcollectionprior-testPREFIXdiagnosticwithmetadataGCcallbacksPREP-only (no GCcollect/tune/profile/SQL/rate/budget/floor changes). Meanwhileactual30218 runsWHOLE5affectedTTY/UI/assets/routes/configmodules inOriginalRoottrustedancestry (`.scratch/ui-r1`), noSourcechange/Source12patches; outcomeunclaimed.

NormalprotectedOriginalRoottargetedWHOLE5UI/TTY/configmodules actual30218exit0:124PASSED53.82s (`.scratch/ui-r1`, log `.scratch/dbj-009/protected-ui-original-root-check-1.log`, review`0ed8cdd3bb7e0f07060af0b8c089d4523b2d35e1652d5603bad42ca91b6e1da7`). ThisexecutespositivecapturesandintendednegativeguardsinactualprotectedHomeancestry, resolvingGate11/tmpfixtureenvironmentrefusals WITHOUTproductorSource12fixturechanges. Doesnotreplacefullstrictgate/all5actualbuiltUI/3wheelchecks. Source11unchanged; remainingauthority-pressurefailurediagnostic stillrequired.

Current acceptance inventory refresh: the validation table now reflects actual Gate12 failure and protected OriginalRoot UI/TTY124 success; stale gate10-running wording was superseded without removing chronology. Existing checkpoint coverage has current complete-Gate11 backend attribution; it does not constitute a green integrated gate. DBJ010 remains unread.

One bounded full-collection prefix diagnostic now actually launched session27075 from protected OriginalRoot, exact ignored driver `cc1f8468ea50c56c050328d4a352f3590213676857615df15a6535e0933292b7`, plan `53fbb765113852bf52f2f279983828142d2178aff3639778a0bf22b9cf5614e9`, Root fullread and independent PK static PASS. Log `.scratch/dbj-009/ipc-prefix-diagnostic-3/actual-run-1.log`; fresh `.scratch/ipc-p3` and `.scratch/ipc-prefix-diagnostic-r3`. Normal default collection and preceding order retained, execution tail after exact target deselected honestly; target arguments/assertions unchanged. Only bounded natural GC callbacks and post-join sanitized error capture; no tuning, collect, SQL or Source change. Actual outcome/drain pending; no acceptance claim.

Actual full-collection prefix diagnostic27075 exit0: 6,191 PASSED/7,592 deselected (52 default +7,540 tail) in1,289.88s. Original failingcase now1,200reads/0errors/0warmuperrors; naturalGC observer valid/restored, two generation0 spans1.094ms/0.528ms, no gen1/2 during measurement. Both Source11 roots exact. Actual testcase lifecycle proves closed producer exit0, matching native/CAS/durable counters and positive byte/frozen-intent/noinventedterminal checks; post-stop scoped process scan empty. Root review `be80f49a2c78bdac121941c827923476b32a4a19950be4ea73f0f13f5145899a`. This is a negative reproduction, not a repair or explanation of Gate12. Root declines speculative source/timing/budget changes; complete unchanged fresh strictgate13 remains required. All prior failure evidence and raw files retained; DBJ010 unread.

After actual prefix drain, reviewed Home23 read-only matcher cd1a9da9/plan5fd2b0f7/peer28eff242 actual68942 exit0. Result `8f21bcb1a8e5aa5df5d59ce7a69902d26be6f0ba22e3742c10e8b3d960553223`; all23wholeSHA/metadata/originalownerlocks, all3Source/runtime/currentstop and close checks pass across2,759,131,136 bodybytes. Logical cross-file potential1,361,051,648 bytes only; no actual saving claim. Root review `6217d281260025c88c4eeb1f8e7d37b09f3e7577a72214be4863bb5be5fadabf`. Separate native comparison/sharing packet must bind this actual result and preserve target bytes/inodes plus all history.

Separately reviewed Home23 native6862510f/boundplan eeee55ab/peer97936f37 actual5088 exit0. Exact1243calls all0/SAME/full1MiB,55same-source locations skipped; native1,303,379,968 bytes. All23wholeSHA/fixedmetadata/originalownerlocks/WAL0/SHM plus all3Source/runtime/currentstop/finalclose checks pass, no verification errors; targetctime-only allowance. Rawresult `e66013fd6a801c7235ee0818c05bad2de6702638fe0d2607aa51bf03845c910b`; Rootreview `b71c1776f542f16b73e6f4deb83da9579a623a6bc7c35c4defe5ab398f769922`. Observed mountfree delta 1302261760 bytes, actualHomeavailable 3802984448; mount-wide caveat, native bytes not physical delta. ALLrawfiles/inodes/logicalbytes/history retained, no DB/WAL/SHM opens/SQL/Source/production changes/deletion/moves. Current strictgate13 still required, no acceptance claim.

Actual fresh Source11 strictgate13 launched2347 in protected OriginalRoot with reviewed68bb0935/plan8180596c/peerafed012e unchanged strict command and same f203 support/two-pytest-argv adapter. Fresh `.scratch/g13/p1,p2`, log `.scratch/dbj009gate13/package-gate-attempt-13.log`; launchreceipt `11655884cab1e839804c5086b019931edca432a2fbad71b46c54c3479a6087e6`. Actual capacity3,802,984,448 bytes after byte/inode-preserving sharing; exclusive current heavy-process scan empty and prior producer absent. Source11 all1,240 files frozen. Gate12 failure remains recorded with unknown cause; fullcollectionprefix6,191PASS is negative reproduction, no speculative source/timing change. Current gate must actually complete all phases; monitor actual capacity. All raw fixtures/history retained; no acceptance/DBJ010 read.

Strictgate13 actual2347 exit2 afterknownfailure normalSIGINT toowneduv3400592:1FAILED/7,353PASSED/52deselected1,581.51s. ALLauthoritypressuremodule (including formerfour-errorcase) andindexedCLI nowPASS. Newfailednode job_observation_functional originaljobjourney: fixtureverifier UNIXsocket path113bytes exceeds AF_UNIXlimit; tracebackconcretebindfailure, noapplicationdefect established. Firstfixturetestkilledafter15sstartup-drainfailure; secondownedfixture3415408 frominterruptedsetupreceivedSIGTERM, subsequent71e4a780 scopedstop provesallownedg13processesabsent. Gatefinalresult `211ffb909b8826351ea9ae5d7617fdd24529e9fe09e8a140385e6b24c55607a5` andlog `15309ef133533a767426fee41ad73fc24d998b09ff17c815c3c110103251cf37` verifyall1240Source11bothroots/support/adapter unchanged. Laterbackend/build/web/3wheel/5actualUI/buildsmokeNOTRUN; Rootfailurereview `18beffd9f30325d1e2065b72648ad91c31c26c68f66c81e2865a41ead4f19f1b`. NextshorterprivateownedHomebasetemp ontrusted64770, noSourceorproductionguardchange; qualifywholeaffectedmodule beforefreshcurrentstrictgate14. Allfailedrawfiles/locks/historyretained; DBJ010 unread.

ActualshorttrustedHomeparentqualification75830 exit0: wholeobservationfunctionalmodule TWOroot/prefix actualoriginaljobjourneysPASS13.05s at `/home/tyler/.q14/p1` (freshcurrentUID0700, Home64770; trustedancestors). No Source/test/app/productionguard changes. Scopedcurrentstopempty. Receipt `228cea7dcf094e75e94c7cd060212547e08d13f741c76e08761faddf07d708e9`, logSHA 52c7909d45dd57da8b82a26f706ffce94109a955796311c0b2d5f0e3be03571e. This resolves concreteGate13fixturepathplacement in affectedjourneys; fullgate14 stillmandatory, capacitypreparationsongoing, allfailedhistoryretained/010unread.

Gate14globalshortHomebasetemp packet3d53e30c isUNADOPTED: independent74afc031 finds unchanged HTTPbenchmark worker requiresarchiveunderROOT/.scratch (helper1304/1359). Wholeobservationmodule2PASS proves socketplacementonly anddoesnotbypass thisguard. Rootplans boundedfixture-only Source12 change afterALLSource11capacityactions: ObservationFixture.self.sockets fromruntime/"sockets" todirectory/"s" (existingfresh0700creation/discoveredrolepaths,113→99bytes). Noapplication/benchmark/guard/humancontract/schema/invariant/ADR change; internaldisposablefixturelayoutonly. CurrentSource11 remainsFROZEN forqualifiedstorageguards; no Sourceedit yet. PreserveallHomepacket/failedhistory; laternewmanifest/bothroots/supportrebind andnormalRepo wholemodule+fullgate required. Decision `.scratch/dbj-009/observation-fixture-path-decision-1.json`; DBJ010unread.

Home11additional4K readonly97993977/plan63896be2/independentpeerab5824d7 actual12532 exit0PASS. Exact17,030,004,736 bodybytes/all11wholeSHA/strictmetadata/originalownerlocks/all3Source/runtime/currentstop andclose checksPASS; peak65,248KiB. Actualresult `60269494d27026e4715ed7706e0909bed26fe661702cafedfc465ebdc4bd053e`; Rootreview `8658d8637db5314c74e5250c6befc5182ad345a2a642a869183e500bfb97f1c3`. Excludes5,433priorMiBdestinations/5,696,913,408bytes; scores688,010neweligiblepages, proposes40,895coalescedranges/1,714,573,312LOGICALbytes only. No actualreclamation claim; separatelyboundnativecomparisonnext. Source11STILLFROZEN/noSourceedit/DBJ010unread.

SeparatelyboundHome11native4K499f2394/planc74706c9/peera8b57a50 actual9903 exit0PASS. ALL40,895calls0/SAME/fullrequested4KiB..1MiB, native1,714,573,312bytes; prior5,433MiBdestexcluded. All11wholeDBSHA/fixedmetadata/originalownerlocks/sidecars/ancestors/all3Source/runtime/currentstop/finalclosePASS, zeroverificationerrors; DBctime-onlyallowance. Rawresult `f555e6f6c731d5932f35b90165db57a919445e619643ccc156247d75884ebd4c`; Rootreview `04ca71882d311fe10c255a120052ec9c8e5e0e38ff4c6b3f63c7f9024ae8a696`. Observed mountfree delta 1642651648 bytes, actualHomeavailable 3070971904; mount-widecaveat/nativebytesnotphysicaldelta. Allrawfiles/logicalbytes/inodes/historypreserved/noSQL/datawrite/deletion/moves/Sourcechange. NextHome36bytefamilymatching/nativeactionbeforeSource12fixtureedit; Source11remainsFROZEN/010unread.

Home36readonly8ee7a861/planfdb04add/peerccbbf0e1 actual77975 exit0PASS: all36fullSHA/strictmetadata/originalownerlocks/all3Source/runtime/currentstop+close checks,4,207,542,272 bodybytes/36originalownerlocks. Result `5f638e7b78fa1c1ae88631be1313ca02cd325c60e8c21a703b562897071e822d`; Rootreview `146c14bd03580383b9a47d86a208b24e1c61237b01b4efc30afba2b54661bc6d`. Logical2,079,326,208-bytecrossfilepotential includesoldalreadysharedranges; no actualsavingclaim. Separateboundnativecomparisonnext; Source11FROZENuntilallcapacitycomplete, noSourceedit/010read.

Finalcapacityaction Home36nativeb64203fb/plan9f02d937/peer60ac6581 actual92520 exit0PASS. ALL1,928calls0/SAME/full1MiB,55same-sourcefilelocationsskipped;2,021,654,528nativebytesincludesoldsharedranges. All36wholeSHA/fixedmetadata/originalownerlocks/WAL0/SHM/all3Source/runtime/currentstop/finalclosePASS/noerrors; targetctime-onlyallowance. Rawresult `c270416732bb586b66f1521142aa4bfef740ae823103175ee174a910a9bb1cb7`; Rootreview `f50ec3d3ac26d43ab246624b936dbc8b2e92d97f39ee1c493939a77eb93bb041`. Actualmountfree delta 716439552bytes, currentHomeavailable 3785793536; mount-widecaveat/nativebytesnotphysicaldelta. ALLrawfiles/bytes/inodes/historyretained, no DB/WAL/SHMopens/SQL/Source/prodchanges/deletes/moves. ALLcapacityactionscomplete/drained; Source11stillfrozen untilnextRootfixture-onlySource12edit, qualification/newgate required.

AfterALLSource11capacityactionsPASS/drain, Rootapplied qualifiedfixture-onlypathchange toRoot+mirror `tests/fixtures/job_observation_server.py`: self.sockets=directory/"s" plusbriefAF_UNIXcomment. OldSHA36c188a2/new4d2c8875, bothOriginal/Mirror preimages preserved `.scratch/dbj-009/observation-fixture-layout-fix-1/`. Existing0700creation/property-basedconsumerlayoutunchanged;113→99bytepath. No app/benchmark/productionguard/schema/publicformat/invariant/ADR/humancontract/dependency change, reasonednoimpact retained. Rufflint/formatonefilePASS. ActualnormalRootwholeobservation+recoveryfunctionalmodules44071 running `.scratch/f14/p1` (same44byteprefixasfailedg13); outcomeunclaimed, newSource12manifest/gatesupportbindingstillpending. OldglobalHomeGate14packetUNADOPTED.

Source12candidatefixturepath wholeobservation+recoveryfunctionalqualification actual44071 exit0:8PASSED62.49s onnormaltrustedRoot `.scratch/f14/p1` (44byteprefixsameasfailedg13). Root+mirrorfixture4d2c8875exact; lint/formatPASS; scopedcurrentf14processscanempty, normalfixturecontextsjoin/drainchecks passed. Receipt `53a91c73d50953f377fb2e3213f3eb2b3b4d64785970e4e1682727611a1cecdf`; logSHA 1786834c48ded1060499fdc960ba191c956903eb515b94ff61418fd01ed842b9. ThisresolvesknownfixtureAF_UNIXpath atnormalRepo placement, no archiveguardwaiver/globalHomeparent. NewSource12manifest/archive/supportreview andcompletefreshstrictgate14stillrequired; alloldfailedattempts/rawfixturesretained/010unread.

ActualRootfreezer289c62e8 exit0/0.49s afterfullread seals Source12/1,240 `c7c5861a918490dda89af33184a338e8035458c2167f7a785e402b96471bb8fc`; manifest12SHA57e7f939/archive398faeae/binding9485783189d2f9f32f89ba83dab0a4660f688d02d5537580a7e41de1a0b3597e. BothactualGit inventories/rows/modes/kinds/hash sets exactbeforeafter; ONLYtests/fixtures/job_observation_server.py path/comment differsSource11, all1,239otherrows unchangedincludingallapplication/benchmarkhelper/human/schema/worker/MCP/wire. Source10actualfullpair/old008wheel+human13 proofs remainexecution/humanbytebound, neverrelabelledSource12runs. Candidate8normalRepojourneys/ruffqualified; no Sourceeditsplanned. Source12specificstrictgate14normalRootScratch+support/binder/peer next; existingglobalHomeGate14packetUNADOPTED; allfailedhistory/rawfilesretained/010unread.

CURRENTSource12strictgate14 actual3025 launchedtrustedOriginalRoot normal `.scratch/g14/p1,p2`: exactunchanged `rtk proxy scripts/check.sh --require-web --with-build`, runnerba40b77a/support8d382a9f/boundplan99a393db/finalplancfc812a3/exactpeerbf7098e0. Rootfullreadfreezer/binder/bothtemplates/diffs/boundplan; actualsupportpreflightbeb83f70 provesall1240Source12bothroots/90deps/Git/tools/browserguards. ExistingadfSource11supportprovenance staysexplicitEXPECTED_PRIOR_SOURCE=11; ALLcurrent source captures/returnedmetadata Source12. Rootexclusiveprocessscanempty, freshOUT/g14absent, currentHome3,749,339,136bytes; log `.scratch/dbj009gate14/package-gate-attempt-14.log`, launchreceipt `3c84b76dfcfc5c07b8a4a684bf67d40ddc32d1347730a1b65b906fa4c7ad2a74`. Alloldfailedgates/rawfiles/logicalbytes/inodes retained, oldglobalHomepacketUNADOPTED. Source12FROZEN/noedits; completeallphases actualoutcome/capacitymonitoring stillrequired, noacceptance/010read.

Beforefuturebuildphase, RootamendsOWNEDvalidationtool temporarypath ONLY afterconcreteinstalledwheel fixture outside-checkoutassertion discovery (`installed_cli.py`164/test_cli_installed_socket153). CurrentdefaultbackendalreadyusesRoot/.scratch/g14/p1, unchanged. EXACTfuturebuildargv alone gets `/home/tyler/.b14/p2` freshprivate0700; originalargs, flags, selection, Source12/support andallotherhelperASTunchanged. Proposal f6185bbc/exactpeer84738204, livehelperpreimage3017b4c6→declaredb86adbc5. Preserveouterfrozenrunner adapter_unchangedFalse/exit99 ifactualstrictscript0; NEVERclaimthatoldpredicatepassed/overwriteitsresult. Amendedacceptance requiresactualscripts/check.sh exit0+ALLphases, Source/supportbeforeafterequal, exactlytwooriginalpytestarglists/perphasepaths, finalhelperhashb86adbc5+exactonly-leafASTdelta. Thisexplicitreviewedpath-onlyproof supersedesonlyself-imposedbyte-identicalhelperpredicate; ANYactualtest/build/web/scriptfailurestillblocksStage2. No product/Source/guard change, no testskip, no globalTMPDIR.

DBJ009 ACCEPTED2026-11-14 against frozen Source12 `c7c5861a918490dda89af33184a338e8035458c2167f7a785e402b96471bb8fc` after actual strict script0 and independent amended validation f260f0cc/full evidence audit064641eb. All required owned checks performed; no remaining owned acceptance blocker identified. Original auxiliary wrapper99/hash-mismatch preserved, not presented as0. All failures, uncertain historical outcomes, cold-profile and external-link/installed limitations remain retained. Scope is source/ownedfixtures only: no push/publication/deployment/live schedules/NAS/mount/security/production-data/existing-archive initialization. Migrated schedules staydisabled; installed rollout remains separately authorized. Rootprepares coherent local green commit; DBJ010 staysunread until delivery. Stages3–5 remain draft.
