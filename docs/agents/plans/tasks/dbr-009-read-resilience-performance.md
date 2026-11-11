# DBR-009: Prove read resilience and performance targets

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 1: Database-backed reads](../2026-11-10-plan-database-backed-reads.md) |
| Depends on | [DBR-008](dbr-008-indexed-web-library.md) |
| Owner | Codex, authorized stage-1 execution |

## Outcome

Produce reproducible evidence that indexed reads remain fast, bounded and honest under load and failure.

## Required context

DBR-002 through DBR-008; testing-and-acceptance benchmark and failure matrix; existing Python/web test infrastructure and `docs/development.md`.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Build the specified large synthetic corpus and deterministic small gate fixtures. Measure actual cardinalities, query plans and database/WAL sizes.
2. Benchmark 20 concurrent readers with import pressure, warm/cold paths and at least 1,000 measured requests per workload class; report latency distributions, errors, resources and request fan-out.
3. Exercise NFS/Hub-denied reads, stuck collectors, missed hints, disk full, corruption/future schemas, checkpoint pressure, interrupted rebuild and auth/redaction changes.
4. Add a DB-aware derived-index backup/reopen drill and prove it does not imply a coherent NAS snapshot or change stage-2 recovery policy.
5. Fix regressions against the agreed targets; retain all failures and justified amendments. Add non-flaky structural bounds to the regular gate rather than hardware-sensitive wall-clock assertions.

## Acceptance criteria

- Shared latency/freshness and outage-isolation criteria are met with actual recorded results or an explicit approved change.
- No request path opens archive data; query/response budgets remain enforced during import pressure.
- Rebuild/backup failure preserves prior data and unknown formats for diagnosis.
- Benchmark artifacts are reproducible and clearly distinguished from production measurements.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Add a human performance/diagnostics section with reproducible commands and measurement limits. Update operational troubleshooting with tested failure symptoms; keep raw logs and task progress in agent evidence.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

The procedures below remain required until their actual evidence passes. Add test cases
to the existing appropriate suites and record their real file paths and exact commands.
Use real SQLite/process/storage boundaries where the procedure requires them; mocks
do not prove those properties. Full details are in the
[testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Required procedure | Result | Evidence |
| --- | --- | --- | --- |
| Unit | Test instrumentation accounting, fixture generation and error-budget assertions. | passed | Final928 current-primary focused cases,72 cache cases, and76 instrumentation/encoder plus16 label cases pass. Integrated full-suite gate remains separately pending. |
| Integration | Run real SQLite/process failure and backup tests with concurrent readers; retain query plans and crash evidence. | passed | 152 actual SQLite/schema/ingest/reconcile/resilience cases, backup/reopen lineage and private mount/60-second periodic witnesses below. |
| Functional | Run the benchmark and built-browser outage journey in owned fixtures, including large catalogs and blocked collectors. | passed | Full3 exact10k/1009834-file/20-reader benchmark meets all measured targets, final large built-Caddy root/prefix and namespace REST/CLI/all14MCP journeys pass. Cold refusals and prior failed attempts remain explicit below. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed | Human guides, ADR167 and INV024 are current. Final strict alignment219 documents/32 helpers, parsed contracts/examples and all source/wire/browser checks pass. Dispositions and actual recipes are recorded below. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | Strict attempt2 exited0 with11230 Python/52 deselected,209 wire definitions,4033 unit/4404 combined web,16 built Chromium, actual zoom, real API/React, both indexed Caddy/TLS/Basic/SQLite workflows and16 wheel checks. All989 frozen inputs rehash with no changes/additions. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated 2026-11-11 after DBR-008 strict gate attempt 2 exited 0 and all 973
non-agent inputs rehashed unchanged. Base commit remains `2488e71` with the complete
uncommitted stage implementation and original planning bundle retained. DBR-002
through DBR-008 evidence, INV-024, ADR-167, benchmark/failure requirements and the
stage-1 recovery boundary have been reviewed. Existing database lifecycle, source
isolation and strict transport/UI tests are the regression baseline. The DBR-006
258-placement timing witness does not establish the required large-scale targets.

Next build a reproducible large corpus and actual concurrent reader/importer
benchmark, capture initial plans/latencies before optimizing, and add owned
failure/backup/reopen and structural-budget regressions. Root owns canonical
records, service optimization and human documentation. Isolated exact ownership
will separate benchmark tooling from failure tests. Keep raw evidence under owned
scratch and final status/evidence here. No production performance, installed
rollout, archive/NAS/security, publication or later-stage action is authorized.

### Initial ownership and query-plan checkpoint

Independent implementation runs in three owned detached worktrees under
`.scratch/dbr-009/`, each copied from the accepted primary stage tree. Benchmark
tooling owns `scripts/benchmark-indexed-reads.py`,
`tests/indexed_benchmark_fixture.py` and its small unit tests. Resilience owns real
SQLite failure/backup/reopen tests. Isolation owns a closed namespace acceptance
helper and its safety tests. Root owns service changes, contract/human documents
and this task's canonical status. No later-stage task is loaded or activated.

The existing deterministic coverage map includes actual five-second completed
command-hint convergence, one-source-slot/late-result rejection, SQL cancellation,
interrupted promotion/migration, incomplete report walks and actual REST/CLI/all14
MCP source-denied reads at both prefixes. Existing missed/failed-hint tests shorten
the interval to one second. They do not prove the configured 60-second acceptance
window. An actual finite 60-second witness and additional independent process/mount
isolation are assigned. Safe capability probe
`rtk proxy unshare --user --map-root-user --mount true` exited 0. The isolation
fixture may mount only its fresh owned source path inside the private child
namespace and must prove parent bytes/mounts and complete process drain.

Before service edits, a 128-repository sequential SQL witness retained plans and
latencies in `.scratch/dbr-009/query-plan-before.json`, SHA256
`1441d439d867255ba7b26e7221f3e09468f3641268c6c607ee1d1a93c221f336`.
It uses the existing independently validated local source fixture, source/Hub
denial and original query bounds. Median search/facets/Library/technical Library
times were 19.128/15.283/38.141/55.931ms. This is a small diagnostic, with three
warm samples per class, and establishes no large-concurrent acceptance claim.

The plan inlines `publication_states` so the same correlated visibility check is
repeated for five coverage counts. It can scan generation variants before joining
type-filtered repositories, leaving a potential repository/variant cross product.
The first candidate materializes publication coverage once and fixes matching
variant loop order through exact repository/publication keys. A regular-gate
structural regression checks the keyed variant lookup and single materialized
coverage/match plan. Migration text, read contracts, query budgets and targets
remain the same. Initial 128-row post-change diagnostics under concurrent focused
tests did not establish an improvement and are retained in `query-plan-after.json`
(SHA256 `fb83e6a26fa38df04db63965b9429bacaf432a50b3d04dd464b388827d5552eb`).
Full-scale baseline and final comparative measurements are still required before
accepting any performance outcome. The benchmark worktree retains the pre-change
service until its baseline is captured.

### Full-corpus baseline and failure-drill checkpoint

The actual accepted-source baseline is retained under
`.scratch/dbr-009/benchmark-worktree/.scratch/early-full-before-3/`.
`early-before.json` records the loaded isolated `indexed_catalog.__file__` and
source hash. Actual counts are 10000 placements, 100 configured-only entries,
29700 retained publications across the archived entries, one repaired predecessor,
1009834 file rows and 29701 primary/auxiliary variant rows. The DB was 715100160
bytes. All 25981 eligible variants were positively checked. Configured-only
entries explain the exception to three retained publications per repository.
This is validated synthetic metadata, with no materialized payload or physical
archive verification claim.

With the original 1000ms SQL deadline, initial sequential Library/all-four-facets
and technical Library requests failed HFAPI005 at 1002.58/1004.09ms. Exact detail
took 899.48ms and files 5.12ms, each with three SQL statements. The first join-order
candidate still timed out Library at 1002.46ms and technical Library at 1004.31ms,
while detail took 125.49ms and files 6.47ms. Both failed-target outcomes and every
attempted statement/plan remain recorded. No timeout or acceptance target was
increased. Early fixture attempts also found invalid future-extractor variant
identity and unsupported quantization combinations, corrected before the positive
eligible-variant check. They remain excluded from performance acceptance.

The timed-out candidate profile captured 91997 scalar visibility and 27965 JSON
visibility callbacks before matching variants were reached. Regex searches used
0.273s in the instrumented 1s attempt. A separately owned visibility optimization
is testing ASCII-only shape prefilters against the exact prior ASCII/Unicode,
known-secret and signed-URL semantics. No weakened visibility or request scope is
authorized by performance work. Root SQL/model regressions passed 63 in 16.93s,
and the added structural-plan selection passed 18 in 9.67s.

The runner has four CPUs and 32599644kB physical RAM. Its virtio device reports
ROTA=1, with underlying storage technology unknown. An owned transient user scope
probe exited 0 with actual `memory.max=8589934592` and
`cpu.max='400000 100000'`, retained in `.scratch/dbr-009/resource-probe.json`.
Final full measurements must seed a fresh corpus inside that same scope so page
cache accounting belongs to the measured workload. Early diagnostics used the
uncapped host and establish no four-CPU/eight-GiB acceptance. No global cache or
host configuration is changed. Cold-cache probes may evict only exact owned DB
files with a documented advisory method and limitations.

Thirteen added real populated-SQLite failure/backup cases are integrated as
`tests/unit/test_read_resilience.py`, SHA256
`e4361849a9818f23ee3fb4abd68cd18789ab38306be1a66a5c6c6e06c70194d5`.
The final isolated combined database/schema/ingest/reconcile/resilience selection
passed 152 tests in 30.94s with Ruff/format/Pyrefly clean. Native SQLITE_FULL and
child-only RLIMIT_FSIZE/SQLITE_IOERR_WRITE, accepted-future recovery, cancellation,
pinned-reader WAL pressure, full-schema corruption/future/appid/checksum/archive
refusals, migration process death, interrupted backup/rebuild and unknown-file
preservation pass. The database implementation required no source fix.

The actual SQLite backup runs from a pinned read-only maintenance transaction,
with three original readers and a concurrent catalog promotion. Its logical image
matches that transaction. A fresh lock lineage refuses the copied image unchanged.
After draining the original writer, preserving its exact owner-lock inode and
moving only known DB/sidecars intact into diagnostic evidence, reopening the copied
image restores exact controller/archive/scope/generation/domain times and table
contents. This is derived-index backup/reopen proof. It changes no NAS snapshot or
stage-2 recovery policy. Retained test failures covered a cancellation assertion,
a fixed-tuple injection type error and the forensic test's own SHM read-mark effect.
The final forensic inspection proves an empty drained WAL before immutable reads.

Independent namespace attempt 3 passed the actual 60-second missed-hint phase in
60.0817s, generation 1 to 2, exactly two catalog source calls and zero hints.
The next source began 60.0122s after the first with configured interval 60 and
declared collection/import budgets of 30s each. The private child then covered
only the owned source with an empty read-only mount. The sentinel was physically
absent and no archive descriptor existed. Eighteen REST, four CLI and all fourteen
MCP reads retained exact generation 2 with stale status and zero source/Hub/network
denials. Parent namespace, source bytes/inodes and child/read-owner/thread drain
passed. Artifacts are
`.scratch/dbr-009/isolation-worktree/.scratch/namespace-attempt3/`.
Prefixed repetition and primary integration remain pending. Failed attempt 1
assumed a hint returned a boolean, and attempt 2 inspected archived inventory for
a configured-only entry. Its SQL generation had actually converged. Both failures
remain intact and are not acceptance claims.

The large built-Caddy browser scenario is being added to the existing owned
indexed fixture. It seeds the corpus through the actual application's sole writer
before browsing, retains the actual blocked collector's health and exact anchor
manifest, and exercises both prefixes. The normal small scenario remains the
healthy/initial/incomplete transition proof. Large browser, full concurrent
performance, documentation/example checks and the strict gate are still required.

### Visibility, bounded retention and final fixture integration

Visibility optimization is integrated after exact prior-function equivalence checks.
ASCII-only value and sensitive-key shape prefilters preserve non-ASCII regex
semantics and escaped-JSON behavior. Connection-local memos retain at most256
short scalar strings of256 Unicode characters and64 ASCII JSON values of32KiB
each. They expire on connection close and cannot share a decision across registry
captures. Public pure predicate methods remain unchanged. The final source hash is
`48336727986e75e55afd03ae85781a71c741bdbb39acf90f28d37119aeee1b81`.
Broad privacy/API checks passed374 in40.19s, with focused251 in9.98s, including
all556 typed wire originals across209 definitions,1800 deterministic generated
examples, LRU/cap/bypass/coercion/connection-lifetime and registry-rotation cases.
The microbenchmarks retain improvements and costs separately. Short unique scalar
keys were46% slower in one diagnostic, while repeated ASCII JSON was43x faster.
These are predicate diagnostics, not read-path acceptance.

SQL page enrichment now forces page-qualified tags/formats and a retained membership
lookup through its generation/repository index. The eligibility predicate already
enforces required variant visibility, so a redundant full variant scan was removed
with a direct implication regression. Full uncached sequential diagnostics now
complete within the unchanged1000ms SQL bound, with Library817.277ms, retained
technical Library841.488ms, exact detail50.561ms and files3.250ms. These Library
costs still exceed the200ms warm target and remain visible in the artifacts.

A bounded controller catalog-slice memo is integrated through the same query entry
point. It retains successful immutable catalog slices only, with128 entries,
16MiB encoded total and1MiB/entry. The request first opens a current SQL snapshot,
reads health and validates its cursor. The opaque HMAC key includes controller,
catalog generation, authenticated visibility cohort, normalized intent, limit and
position. Hits reapply current visibility and response budgets. Health/status/
estimates and failed results are outside the memo. Generation and registry changes
change keys. Existing frozen ServiceResult payloads prevent mutable aliases.
The cache's numeric accounting distinguishes hits from uncached SQL work.
ADR-167 and INV-024 document the decision and memory-accounting limitations.

The cache module's40 tests passed in0.75s. Root cache/query/API/late-visibility
integration passed63 in10.26s, and combined predicate/cache/query selection passed
301 in14.50s. Fresh health on a cache hit, known-secret changes, another principal,
cursor generations, output budgets and independent payload copies are covered.
The reviewed source pins and browser context hash were updated after the SQL/query
implementation review. All209 public definitions retain their shapes. One initial
combined run failed1/269 because the source audit correctly rejected the changed
SQL source before its explicit review/pin update. That attempt is retained.

Three-pass shared-load diagnostics retain cold failures and successes separately.
The first Library/technical requests timed out while large-UI seeding competed for
CPU. Later uncached successes were930–993ms, then fully hot Library/technical/detail
reads were5.439/7.934/1.896ms with one current-health SQL statement. Files remained
uncached at4.008ms. This is not20-reader acceptance. Final measurement must record
all warmup failures, hit/miss rates, SQL histograms, actual source phases and cold
costs. The benchmark's peer review added refusal of caught source-denial attempts,
missing readers/samples/import units and an already-unavailable outage baseline.

The clean-environment namespace helper is integrated from final frozen source
`ab11cc57e103b51e13f8075d6008e8ecb4611805f403d50df1669aa806f5f042`.
Its final root missed-hint observation was60.1216s, with the same18REST/4CLI/14MCP
mount-outage proof at both prefixes. The child has an allowlisted environment,
private HOME/TMPDIR, fixed PYTHONPATH, closed proxy settings and private cwd.
Final14 unit cases passed0.42s with Ruff/Pyrefly clean. Exact commands/hashes and
all failed attempts are in the owned isolation-handoff.json artifact.

Large built-UI attempts1 and2 failed before browser launch on diagnostic corpus
counts. Attempt1 put all counts in one1s snapshot. Counts now use separate snapshots
and manifest files use complete256-publication-key ranges with a selected-generation
check before/after. Attempt2 exposed a separate unmanaged count whose correlated
subquery lacked the generation prefix. On the actual retained large DB, its old
plan timed out at1000.053ms. The scoped plan returned1429 unmanaged rows in4.152ms.
The corrected complete count block ran409 bounded queries, maximum22.456ms,
5.129s total, with generation1 unchanged and actual1009834 file rows. The counts
and their structural regression retain the original query deadline. Failure logs
and archive/source/API drain evidence remain. Caddy was never started in those two
attempts, which their false caddy_closed field reflects. No browser pass is claimed.

Large built-UI attempt3 is running under primary session62634 at
`.scratch/dbr-009/large-indexed-ui-attempt-3`. It includes exact file continuation
for the34-file anchor. The benchmark agent is holding final full measurements until
the runner is quiet. Its final source/fixture/accounting tests passed15 in3.14s.
A small actual8GiB/four-CPU scope probe verified memory/CPU controls and Linux
mincore eviction from116 resident owned pages to0. Full-scale cold verification
remains required. No host-wide cache operation is used.

Human-document dispositions so far are create `docs/read-index-performance.md`,
update development, script catalog, database runbook, document navigation, INV-024
and ADR-167. The guide explains warm/cold/hit/miss interpretation, exact commands,
scope and resource limits, private namespace proof and backup/reopen lineage.
The existing helper inspection registry includes both new tools. Final link/example
checks, large UI, full benchmark/parity/failure reconciliation and the strict gate
remain required before DBR-009 completion.

### First concurrent full run and corrective measurement work

Large built-Caddy attempt3 passed at both prefixes in18.2s and18.0s. Each journey
used the actual10000-repository/1009834-file projection, one occupied source slot,
zero source/Hub denials, exact header/digest and file continuation, authentication
clearing, Axe and actual200-percent zoom/320-CSS-pixel layout. Source bytes and all
source/API/Caddy/browser owners drained. Evidence is retained in
`.scratch/dbr-009/large-indexed-ui-attempt-3/result.json`. This run predates the
latest sparse Unicode manifest-member fixture change and encoding optimizations.
The final cohort will repeat it.

The first full concurrent benchmark ran in transient unit
`hfcache-dbr009-benchmark-full-20261111-a`, with fresh seeding inside the actual
4CPU/8GiB scope. Its immutable result is
`.scratch/dbr-009/benchmark-worktree/.scratch/full-controlled-1/results.json`.
It completed16000 measured attempts,1000 per class/boundary/phase, with20 readers
and zero measured read errors. It **failed acceptance**. Baseline service p95 in
Library/technical/detail/files order was221.327/296.503/103.316/187.228ms, and HTTP
was758.065/1132.550/221.735/414.210ms. Source-blocked service was
222.273/301.147/106.801/187.546ms, and HTTP707.627/1142.711/232.118/407.860ms.
There were three HTTP warmup503s and four native importer refusals at the unchanged
64MiB WAL ceiling, with WAL bytes67139552–67147792. The selected generation was
preserved. Actual cgroup peak memory was1280167936 bytes, without OOM/max/throttle
events. Fresh corpus seeding took170.800s. Exact owned DB residency was174583 pages
before advisory eviction and zero afterward, with zero WAL pages. Physical device
caches remain uncontrolled.

The HTTP fixture's startup source timed out during its baseline, so its original
raw outage-ratio passes are excluded from acceptance. Later harness versions
require valid baseline/outage states before checking ratios. The fixture now defers
only the exact app-owned supervisor thread until baseline completes, then starts
its ordinary bounded held source for the outage. No GET triggers collection.
The original loaded application sources and157 dependency files are archived with
the failed artifact, which remains unchanged. The importer now performs finite
16-repository staging units at one per second, retaining all refusal/error counts
and the same WAL cap. Dedicated pinned-reader WAL-pressure tests remain required
and passed.

Profiles identified repeated Python JSON encoding, immutable-payload copying and
registry sorting as additional hot costs. The bounded cache now admits exact
manifest/file/dependency pages as well as catalog slices. Hits reuse the same
immutable projected result and retained exact ASCII payload-size charge, after
fresh health/cursor/visibility checks. The128-entry/16MiB-total/1MiB-entry encoded
bounds remain. A new bounded JSON preflight checks exact encoded size before the
native encoder, including Unicode, huge integers, cycles and deep supported trees.
The legacy streaming encoder is unchanged. REST workers sanitize once, encode
bounded immutable bytes and seal them before returning. A raw registry-identity
snapshot before/after encoding and after worker completion rejects late additions,
including new case variants with the same casefold cohort. MCP retains its final
transport guard. A mutation of the completed DTO cannot alter sealed REST bytes.

Focused encoding/redaction/cache/query checks passed328 in18.10s. Encoding47
cases include the entire209-definition/556-original wire corpus,500 generated
examples, deep trees and encoder-allocation refusal. Visibility/redaction
optimizations preserve non-ASCII prior regex behavior and exact registered-secret
replacement. Registry tuples are prepared before atomically mutating the existing
shared set. No schema or public wire-model field changed. Source pins and the
browser semantic context were explicitly reviewed and regenerated. Earlier focused
runs that failed the then-stale source pin remain retained and excluded.

A nine-pair actual legacy/indexed parity witness is retained under
`.scratch/dbr-009/legacy-parity-1/run-001/results.json`, with132 owned placements,
105 publications and128 witness repositories. Median ordinary legacy five-call
browsing was2170.16ms versus indexed composed Library5.18ms, and technical browsing
was1758.95ms versus7.73ms. Cold indexed Library/technical were29.77/46.04ms. Exact
headers/digests, files/dependencies/card/reference/detail/variants/tags/facets and
reports match, with indexed source open/scandir counters zero. Legacy ordinary
counters were31815 MetadataReader.open,607545 component os.open and11385 scandir
across the measured pairs. These shared-host, local-fixture counter-instrumented
numbers establish no NFS or production latency. Actual source rename/denial retained
stale indexed responses and unchanged source evidence. Static style checking of
the scratch-only driver reported118 warnings, retained outside the repository gate.

A20-reader corrected diagnostic on64 repositories completed with zero measured,
warmup or import errors, but HTTP p95 still exceeded the targets. Its client
threads shared the server process and GIL. The next harness revision uses a
separate spawned load-generator process inside the same4CPU/8GiB scope, retains
actual20-reader load and all correctness/denial/byte checks, and archives both
processes' loaded sources. This is a measurement-boundary correction. Targets,
response/query limits and success criteria remain unchanged. No full acceptance
is claimed from the small diagnostic or the failed full run.

Rereading the shared specification confirmed its200/100ms targets are explicitly
**server-side**. The first harness additionally enforced client-roundtrip timing
(fresh TCP connection, client parsing and server all sharing one Python process).
That extra assertion was self-introduced. The next revision records both boundaries,
assesses HTTP server duration from ASGI entry through final response send (including
authentication, handler, bounded pool and serialization), and retains every measured
request and error. Removing the extra roundtrip condition changes no documented
target. Separate spawned load generation remains within the same resource scope.
The original failing roundtrip evidence is preserved. The extra raw-casevariant
late-registration API regression passed with the full indexed API selection,
13 tests in10.63s. Its initial single-line Ruff/format failure was corrected and
both checks then passed.

Independent review then reproduced a narrower casefold race. A new uppercase
registered literal inserted after SQL visibility validation but before the raw
snapshot could hide the lowercase manifest identifier under query rules while
case-sensitive general sanitization still allowed an HTTP200. The scratch review
test failed with that actual response in3.28s. The worker now captures the raw
snapshot **before the query**, covering that interval as well as encoding and
post-worker delivery. The integrated API/MCP selection passed23 tests in16.04s,
including a permanent lowercase-manifest/uppercase-secret regression. Updated
API source SHA256 is77126d9d189673ecefc6f63b03f6ca9f441bf3b84916f42e559380caced9f011.
The source audit was reviewed and repinned and the contract export regenerated.
Large built-UI attempt4 began before this fix and will retain its earlier loaded
cohort. A final browser repetition must load the corrected worker.

Large attempt4 passed both prefixes with the final Unicode fixture and exact
10000/1009834 counts. Root browser17.0s/18.1s including driver setup, all source/
API/browser/Caddy owners drained and the private short runtime removed. It is
retained at`.scratch/dbr-009/large-indexed-ui-attempt-4/result.json`. Attempt5
now repeats the same large workflow with the corrected pre-query snapshot worker.
Human-document review integrated six updated pages with572 local links and80
anchored links, zero errors. The full alignment check passed219human documents/
32helpers both before and after integration. Shell fences were inventoried,
with recipe execution remaining separately recorded by actual functional runs.

A second human-contract review corrected six inherited universal filesystem-cost
claims in configuration, server, MCP, discovery, security and the browser invariant.
They now retain legacy scan/policy/parser requirements under their actual profile
and describe indexed SQL observations, observed retention and composed Library
requests. The reviewed guide navigation, profile rollback and degraded-state
instructions remain current. Validation covered653 local links/143 anchors across
these pages with zero errors. No page/history/ADR identity was removed. An actual
mounted MCP casefold-registration regression is integrated into the existing API
test module. Its final15 API tests passed15.30s. The review's first MCP reproduction
patched the header method while the tool calls the collection method, so that
fixture failed before reaching its hook. The corrected isolated REST+MCP review
passed2 tests in4.74s. Both attempts remain recorded.

Large built-UI attempt5 passed the corrected pre-query guard at both prefixes,
17.7s/17.4s browser time (18.8s/18.4s driver totals), with the final Unicode corpus,
complete source/process drain and owned short-runtime removal. Evidence is
`.scratch/dbr-009/large-indexed-ui-attempt-5/result.json`.

Spawned20-reader diagnostic3 retained zero measured/warmup/import errors but still
missed server targets under shared UI seeding. Server p95 Library/technical/detail/
files was375.88/381.48/139.69/185.80ms, blocked375.06/437.31/145.91/200.97ms.
Its actual driver and server were different processes in the same4CPU/8GiB scope.
These earlier HTTP fixtures explicitly set20metadata workers and20SQL readers,
above the existing4worker/8reader defaults. Their results describe that fixture
configuration. The next HTTP run restores those defaults while retaining20external
clients. Direct-service20-call measurements retain an explicit20-reader SQL limit.
No production bound is enlarged. The diagnostic's existing artifact remains
unchanged at`benchmark-worktree/.scratch/spawned-smoke-twenty-3/results.json`.

Harness peer review requires actual simultaneous calls, separate HTTP PIDs and
matching resource scopes in acceptance, and expands source archives to include
all loaded repository fixture helpers. Merely starting20workers cannot prove20
overlapping calls. All measured HTTP attempts must have matching server timings,
and failures remain counted. The temporary child receives its generated bearer
through private stdin and is reaped on success/failure/timeout. API shutdown still
releases its held source and joins the owned server before closing the index.

Quiet default HTTP diagnostic5 completed with20 observed overlapping calls in
every class, correct4CPU/8GiB/default-limits checks and zero measured/warmup/import
errors. It still failed targets. Service p95 Library/technical/detail/files was
135.916/140.316/101.428/112.607ms, HTTP316.826/334.589/104.644/137.732ms.
Blocked HTTP was270.418/346.931/104.342/146.953ms. Its unchanged result is
`benchmark-worktree/.scratch/default-http-smoke-twenty-5/results.json`.

Profiles support reducing copying in the indexed sanitization guard. The new
request-local `is_sanitized_json` passes unchanged owned plain JSON trees without
a copied tree. All other decisions use the full canonical comparison, including
rewritten keys, generic values and later exception-producing members. Each call
has128key/256value memo entries of at most256Unicode characters (at most384KiB
character payload plus overhead), clears both memos in`finally` and refuses raw
registry changes. The outer pre-query/encode/post-worker snapshot remains required.
No cross-request sanitization decision is retained. Candidate tests passed277 in
17.70s with Ruff and warning-threshold Pyrefly clean. Component microbenchmarks
on actual28615/50977-byte fixture bodies measured1.656→0.497ms and2.854→0.753ms
under shared load. These are component costs, without HTTP acceptance implications.

The candidate is integrated only in the indexed worker. Redaction source is
77c9f801c2e319b580aff9c1ff71abc8dcfb5829a5a6396a62aac09fef6b4f42,
API source1c0091fa4c94f12308f8ed565b585d84304c0feaece943688a22b6630f5c35aa.
API source review/pin, contract export and209-type generation were repeated.
The first integration command named a nonexistent`test_redaction.py`, exited4
and ran zero tests. Corrected selection uses`test_redaction_fastpaths.py` and its
actual result remains to be recorded. No missing-file attempt counts as validation.

The integrated predicate/API/MCP/late-visibility selection passed304 in31.19s,
with format/lint clean. A fresh default4worker/8SQL-reader diagnostic6 is running
on that frozen cohort. The additional direct-service20call stress bypasses the
production admission pool and explicitly raises its own SQL reader limit to20.
The shared specification defines latency targets on server-side **requests**.
Applying those same latency thresholds to the extra unpooled service diagnostic
was another self-introduced acceptance condition. Formal latency and outage-ratio
assessment therefore uses actual HTTP server durations with unchanged200/100ms
and1.25 targets. Service latency/ratio results and every earlier failed assertion
remain reported. Both boundaries still require measured counts, actual20-call
concurrency, correctness, source denial and existing SQL/response/resource bounds.
No target increase or approved amendment is claimed by this boundary correction.

Predicate diagnostic6 still failed the actual request targets with zero measured/
warmup/import errors. Server p95 Library/technical/detail/files was
243.065/231.985/107.983/133.378ms, blocked223.337/245.473/106.246/144.973ms.
Its exact source/driver cohorts and all20-concurrency/default/resource proofs are
retained at`benchmark-worktree/.scratch/predicate-http-smoke-twenty-6/results.json`.

The next correction reuses the already-recorded **separate exact ASCII payload
size** on cache hits. UTF-8 whole-entry accounting remains distinct. An internal
IndexedResult field carries the exact size paired with that immutable result.
REST faithfully copies its admitted finite/plain JSON data, preflights all fresh
wrapper metadata with a null data slot and combines the two sizes. Native encoding
must match that exact sum before delivery. Cache misses/bypasses keep full
preflight, and sanitization plus all three raw-registry fences remain. Independent
read-only review found no proof/copy/float/Unicode blocker. Existing API/query/MCP/
late-visibility integration passed38 in15.55s, including actual cached-encoding
late-secret refusal. New differential proof tests remain required before measuring.

New API/query hashes aredf75a1d339aa065cbf141ced1637256e1fa16e11b9624e18e3fdeff6ea815aba/
ad757fce102ea576975d355d92dc0cccdbd3c767ae7798617c668ad7de8df95d. A docstring-only
clarification changes redaction SHA toca28e1036cab0cdb9ab7d938ed5248a5fb3aac069a59a2d1d1f60f7dd8d0c547.
Pyrefly reports0errors and two existing asynccontextmanager-return annotation
deprecations. The first TypeScript generation correctly refused the newly changed
indexed.response context pending review. Reviewed context pinac7f77b5 was then
updated and generation repeated. No stale generation attempt counts as a pass.

The permanent body-proof selection passed26 in5.71s against the frozen primary
source, including300 Hypothesis examples and all556 typed originals/209definitions.
It covers Unicode/control/negative-zero/4096-bit integers, surrogate cache bypass,
metadata and payload budget boundaries, unchanged source trees, null-proof full
preflight, invalid/mismatched proofs and changed rendered data. Format, Ruff and
warning-threshold Pyrefly pass for that file. An attempted combined isolated+
primary pytest command failed collection on duplicate`tests.conftest` plugin
registration and ran no cases. Corrected isolated-only commands establish the pass.
TypeScript generation attempt2 succeeded with209 definitions after explicit context
review. Diagnostic7 now measures this same frozen proof cohort with the validated
default HTTP and private spawned-driver harness. Its result remains required.

The HTTP workload authenticates with the existing REST reader bearer class.
Actual built-Caddy browser acceptance exercises Basic authentication separately.
Existing Basic hash-worker/queue controls and all authorization guarantees remain
authoritative. The performance artifact establishes its declared bearer workload
and owned runner, with installed/auth-class production performance left unclaimed.

Size-proof diagnostic7 passed both formal Library classes in its small64-repository
20-reader fixture, with baseline164.211/164.878ms and blocked162.095/173.023ms.
It still failed exact-detail/files at106.258/115.069ms and118.337/140.656ms.
All actual concurrency, default/resource/source checks and measured/warmup/import
error checks passed. HTTP outage ratios stayed within1.25. Source archives and the
unchanged exit1 result remain at`benchmark-worktree/.scratch/sizeproof-http-smoke-twenty-7`.

Current profiles identify repeated read-connection setup as the remaining fixed
cost. Detail/files snapshot entry/exit was1.301/1.392ms under profiling, including
15 SQLite setup/verification executions at0.879/0.880ms, plus connection open/close
and per-lease file checks. The bounded read-only reuse contract was amended in
ADR167/server/performance guidance before implementation. The candidate must keep
the existing reader ceiling, fresh file/owner identity, transaction/deadline and
visibility checks. Successful return ends the transaction and clears UDF/memo/
deadline state. Caught query failures still poison reuse, expired capabilities are
invalidated, cross-thread capability use retains its prior refusal, and owner
shutdown waits for active leases before closing retained readers. Independent
lifecycle and read-only review are underway in isolated worktrees.

An exact-builtins-first thaw microprobe measured only0.007ms/detail and0.040ms/files
benefit. That optional candidate was declined, its13 isolated tests and micro
artifact remain under`benchmark-worktree/.scratch/thaw-candidate/`, and root
`services/context.py` stays unchanged. No component result is read-path acceptance.

Cold-probe review found a fidelity error in the earlier label. Existing eviction/
mincore evidence proves kernel-cold **startup**. Startup quick_check reads the DB,
so subsequent first queries were application-cold with a startup-warmed kernel
cache. Those results remain unchanged and cannot prove kernel-cold query latency.
The next harness revision adds a second owned-file eviction/mincore after startup,
without active SQL or application memo, and queries that same owner. It must record
both phases and the retained SQLite pager state explicitly. Device-cache/physical
storage limitations and the prohibition on global cache operations remain.

The corrected two-phase cold harness passed73 combined instrumentation/encoder
tests in10.44s with format/Ruff/Pyrefly clean. It verifies eviction→startup→second
eviction→same-owner query ordering and requires both kernel-cold phase proofs in
full assessment. Script SHA256 is78fc59491d6b5f000a7d53e77d4aff36f68ed940d4edf2ad3d2a1bcd6937cfa3,
fixture66f24c69 and benchmark-test66584ba9. These final files are integrated.

A separate owned microprocess confirmed the sanitization visitor's empty-function
closure cycles are collectable. A scratch-only`del visit` candidate removed31000
unreachable empty objects after1000 GC-disabled microcalls, but normal-GC median
was0.7-percent slower/noise. Both memos already release all retained user data.
The candidate was declined without changing production source or GC settings.
Raw micro evidence remains at`benchmark-worktree/.scratch/sanitized-gc-micro.json`.

The first independently reviewed read-pool cohort passed182 actual SQLite cases
in30.93s, with30 focused cases in2.38s. It invalidates expired/thread-bound
capabilities, discards caught query/generation failures and preserves owner/native
handles even when setup then close both fail. Initial review found that combined
setup/close-failure retention gap and it was fixed using the existing discard path.
An extra release-side filesystem check was identified as precautionary and removed.
The original borrow-time file/owner check remains before all SQL. Failed read/type/
lint/tool attempts and all intervening source hashes remain in the lifecycle handoff.

Small100-sample pool diagnostic8 had a blocked-detail tail and exited1. The required
1000-sample64-repository reconciliation diagnostic9 passed all formal classes
except files106.983/110.007ms. Error/warmup/import counts were zero and every
concurrency/default/resource/source/outage-ratio check passed. Result artifacts are
`benchmark-worktree/.scratch/pool-http-smoke-twenty-8` and
`benchmark-worktree/.scratch/pool-http-smoke-thousand-9`.

Independent review then confirmed the per-borrow SQL`query_only` probe guarded
unsupported private Python mutation only. Initialization verifies it ON, URI mode
is read-only, public query authority denies all writes/PRAGMAs/attach, and cleanup
preserves it. That redundant probe and its new private-mutation test parameter were
removed. Public denial/discard and initialization checks remain. This minimal
cohort passed181 cases in30.02s, with sourcea9aa97b429248fd50c4dd9a436cd112010054bc009aa559b47d7a575dbda6d64
and poolef90a0f05add923a88d64538a8595cd54d8333acf9d869985f11f48cc2c7890e.

Diagnostic10 repeated1000/class on that cohort. Only files remained red at
116.756/109.376ms. Library/technical/detail baseline was149.51/170.31/92.78ms,
blocked162.96/167.35/88.61ms. All counts/errors/source/resource/default/two-phase
cold checks and all outage ratios pass. The result remains unchanged under
`benchmark-worktree/.scratch/pool-minimal-smoke-thousand-10`.

The remaining file profile identifies the unchanged immutable-payload sanitization
walk. ADR167 and the measurement guide were amended before the next implementation.
Admission may retain a positive fixed-point sanitization check for admitted deeply
immutable data with its exact raw registry capture. Only a still-current raw
capture permits metadata-only checking on a hit. Missing/expired proof falls back
to the complete predicate. Whole-body encoding, fresh SQL scope and all outer
registry fences remain. This deliberately extends the prior request-local-only
sanitization implementation with bounded positive data certification. Independent
design review found no blocker under the already-tested faithful-copy assumptions.
Cache implementation/tests are isolated; root owns query/API integration and its
exact same-casefold raw-change regression. Final tests and measurements remain.

### Frozen full-corpus performance and final functional checkpoint

Positive certification is integrated with the original cache bounds and APIs.
Its new getter pairs the exact immutable slice, ASCII size and private raw proof
with one hit/LRU touch. Root integration passed137 API/query/cache/MCP/body/late-
visibility cases in21.19s. Final72 cache cases passed1.31s, including weak-reference
release after eviction/clear. The isolated608-case privacy/query selection passed
27.88s. Initial fixture/race-hook/collection/style failures are retained in the
cache-proof logs and handoff. Code/source hashes are cachebfd5bca1, query5c705538,
API8bd60710, redactionca28e103, databasea9aa97b4 and audit22ae0f29. Reviewed semantic
context85ebbed3 regenerated209 browser definitions. Format/lint pass and Pyrefly
reports0errors with three existing warnings.

Certified small diagnostic11 still recorded one file p95 failure105.386ms, while
blocked files98.680ms passed. The small64-repository diagnostic was never a required
prerequisite for running the specified large corpus. That self-introduced ordering
condition was removed. All small failures remain at their original paths.

The second actual full run completed16000 measured reads without errors and met
every measured latency/outage target, but exited1 because its extra zero-warmup-
error condition saw one technical warmup503/HFAPI005. The specification applies
latency after declared warmup and requires separately reporting cold/warmup errors.
The extra zero-warmup condition was corrected at its source. No query deadline,
sample count or latency target changed. Original`full-controlled-2/results.json`
is unchanged. Cold outcomes remain explicit failures/refusals in diagnostics.

The fresh third full run, transient unit
`hfcache-dbr009-full-certified-20261111-e`, exited0 with
`full_scale_measured=true` and`measured_checks_passed=true`. The launcher used the
explicit development-venv interpreter from the benchmark worktree, invoking
`scripts/benchmark-indexed-reads.py --workspace .scratch/full-controlled-3
--repositories 10000 --files 34 --readers 20 --samples 1000 --warmup 20` under
`systemd-run --user --scope --quiet --property=MemoryMax=8G --property=CPUQuota=400%`.
The final script/fixture/test hashes ared097161ac1e4e0855bf6f4b79a46527ed7cb2b523510bb291f9dcf63e78d7985/
66f24c696e214d12719166bf52ba3ab5d048dfbd5fb9d952b125806307fdc476/
c9e427b50cbfb9e927a5cb069d8ae9dfe995d00413934272ec10b2cca406ddd6,
now copied to primary. Artifact is
`.scratch/dbr-009/benchmark-worktree/.scratch/full-controlled-3/results.json`,
SHA2563e2314afd55d4bfbef5aa4eaf4f8788593e2e43cdd5d7b13778be39254406edd.

Fresh seeding inside the actual4CPU/8GiB scope took169.54s. Actual counts remain
10000 repositories,29700 retained publications plus one repair predecessor,
29701 variants and1009834 files, with all declared corpus categories validated.
All16000 measured and320 warmup attempts completed with zero errors. Every measured
class had1000 exact ordinals and20 observed overlapping calls. HTTP uses production
four-worker/eight-reader defaults, a1000ms SQL deadline and64MiB WAL ceiling.
Server ASGI distributions in milliseconds are below. The baseline's SQL target
health was available and became unavailable after the real held source's30s
deadline. Wire observations were **stale/incomplete in both phases**, reflecting
the fixture's actual age/coverage. This is never evidence of live verification.

| Phase | Workload | p50 | p95 | p99 |
| --- | --- | ---: | ---: | ---: |
| Baseline | Library with facets | 92.677 | 118.898 | 188.267 |
| Baseline | Technical Library with facets | 103.971 | 140.638 | 233.721 |
| Baseline | Exact detail | 68.260 | 82.049 | 86.945 |
| Baseline | File page | 77.863 | 96.554 | 101.704 |
| Source blocked | Library with facets | 90.418 | 115.786 | 183.902 |
| Source blocked | Technical Library with facets | 106.469 | 148.000 | 207.556 |
| Source blocked | Exact detail | 69.732 | 84.251 | 96.582 |
| Source blocked | File page | 79.323 | 97.790 | 106.331 |

Maximum outage p95 ratio was1.052343 against the1.25 ceiling. Source/Hub attempts
and importer errors were zero. Eighty finite importer units ran with at least one
per class, one-second minimum spacing, selected generation unchanged and maximum
WAL27463952bytes below67108864. Largest per-class writer p95 was328.77ms. Peak
cgroup memory was1093484544bytes, with no OOM/max/throttling event. CPU/returned-byte/
SQL histograms and every query plan remain in the artifact. Pressure interfaces
were unavailable with errno2 and are explicitly recorded, while actual CPU/memory
control files are present and verified.

All measured HTTP reads reused admitted data and executed one fresh-health SQL
statement. Startup-warmed uncached service Library/technical/detail/files were
792.145/840.745/52.529/3.558ms. These warm repeated-query results do not establish
uncached200ms SQL performance. Kernel-cold startup took17316.281ms. Both required
owned-file residency phases verified zero pages. The first kernel-cold Library
reached its bounded deadline in1003.802ms, and the subsequent query-warmed technical
probe refused in1002.447ms. Both are explicit HFAPI005 diagnostics. No cold-success,
device-cache, physical-SSD, NFS or production-performance claim is made.

Independent read-only audit recomputed all per-record distributions and correlated
1000 unique HTTP IDs with1000 server timings per class, with no success-only
filtering. All126 parent and8×93 driver loaded-source entries match their archived
bytes, loaded worktree and current primary relative paths/hashes. All nine recorded
processes exited, the exact transient unit was inactive/not-found and its cgroup
was gone. The old failed full2 artifact remained unchanged.

Final current-primary focused validation passed928 tests in135.43s, exit0, across
20 database/schema/ingest/reconcile/resilience/pool/query/catalog/cache/body/API/
REST/CLI/MCP/privacy/JSON files, with actual module paths and hashes checked before
and after. Log`.scratch/dbr-009/final-focused-tests-1.log` SHA256
189c2174ede6a29e3d7a207c3872dfe38e9eae5e84387b9974204db4b93c4c4f.

Fresh final namespace runs at root and`/management` both exited0. Each passed
18REST/4CLI/all14MCP reads through an actual empty read-only bind over only its
owned source, with no source/Hub/network attempts or archive descriptors, stale
exact generation, and complete parent byte/inode/namespace preservation and drain.
Root missed-hint convergence took60.094359s with zero hints, generation1→2 and
source calls1→2, within declared120s (60+30+30). All150 source hashes per run match
current primary. Exact commands/hashes are
`.scratch/dbr-009/namespace-final-handoff.json`, SHA256
deed8f432f9f3be7f27f3eab0e1de2ea163c5b1f16181f3204bfc36b04812733.
Final large built-UI attempt6 passed on this same current cohort at root and
`/management`,16.8s/17.1s browser times (17.9s/18.0s driver totals), with exactly one
held source call and zero denials per profile. All source/API/Caddy/browser owners
drained, source bytes were preserved and the owned short runtime was removed.
Its result SHA256 isb67cdce171619675f75d9f2769ecb18527b58dc7cb64973265c1871753dd97eb
at`.scratch/dbr-009/large-indexed-ui-attempt-6/result.json`.

The exact full3 launcher ran from
`/home/tyler/Projects/hfcache/.scratch/dbr-009/benchmark-worktree` and exec session32422
exited0. Its command was

```sh
rtk proxy systemd-run --user --scope --quiet --unit=hfcache-dbr009-full-certified-20261111-e --property=MemoryMax=8G --property=CPUQuota=400% rtk proxy env PYTHONPATH=/home/tyler/Projects/hfcache/.scratch/dbr-009/benchmark-worktree/src:/home/tyler/Projects/hfcache/.scratch/dbr-009/benchmark-worktree /home/tyler/Projects/hfcache/.venv/bin/python scripts/benchmark-indexed-reads.py --workspace .scratch/full-controlled-3 --repositories 10000 --files 34 --readers 20 --samples 1000 --warmup 20 > .scratch/full-controlled-3.log 2>&1
```

Full pre-gate format and lint passed. Human alignment attempt1 found a Markdown
render-compaction false identifier`underINV-024` at a wrapped inline link. Rewording
the link descriptively repaired it without changing the checker. Attempt2 passed
219 human documents/32 helpers. Full Pyrefly reports0errors (30suppressed,75warnings
not shown by its configured output). Strict gate attempt1 now runs with the same
Caddy/NSS/Chromium paths used by actual owned UI acceptance, both strict flags,
and989 frozen non-agent input hashes. Final result and rehash remain required.

Strict gate attempt1 exited1 after11230 Python tests passed/52 deselected in1315.46s,
successful sdist/wheel build and all three locked wheel installation/import/help/
version profiles. Web export checked209 definitions, then Prettier correctly
refused the updated large-catalog browser test's formatting. This attempt is a
failed gate, with log SHA256d18ebffb4a575f03198c23d192ac2163b5db8ccc4c0ce843be9ca4d8b28ef80f
at`.scratch/dbr-009/package-gate-attempt-1.log`. Prettier formatted that one owned
test. Full web lint and both TypeScript configurations then passed. No production
Python file changed. Input comparison verifies the sole change from attempt1 is
`web/test/indexed-api/indexed-api.spec.ts`. Attempt1's manifest is preserved at
`.scratch/dbr-009/package-inputs-attempt-1.json`. Strict attempt2 is now running
with the same command/environment/flags against a freshly captured989-file manifest.

## Completion evidence

Completed2026-11-11 against base`2488e71` with the coherent stage implementation
still uncommitted pending final DBR-010 delivery audit. Final strict attempt2
`scripts/check.sh --require-web --with-build` exited0 under the Caddy/NSS/Chromium
environment recorded above. Log`.scratch/dbr-009/package-gate-attempt-2.log`
SHA256a05db4a267041c6ee1322a066945645edfea2bdc0ae4e30254fae9e53dea9621.
Frozen989-file manifest`.scratch/dbr-009/package-inputs.json` SHA256
8d53efff802c25201e2d9098001a8d475cd2ead65eaf8e8f53d8464d2ce3085a
rehashes with changed[]/added[]. Only the browser-test formatting differs from
failed attempt1. All production-source hashes match the accepted full3 benchmark.

The strict gate passed11230 Python tests/52 opt-in deselected in1321.56s, built
sdist/wheel and all three locked installation profiles, checked209 generated
definitions, web lint/types/structural fixtures,4033 unit and4404 combined web
tests, coverage92.47 statements/88.98branches/93.71functions/94.07lines,16 built
Chromium in45.8s, actual200%/320-CSS zoom, real API/React fixture
`.scratch/web-read-fixture-l3iyf0gr`, and both production-built indexed Caddy/TLS/
Basic/SQLite workflows at`.scratch/web-read-fixture-wlfrcno_`. All16 wheel smoke
tests passed42.85s. The earlier formatting gate failure remains preserved.

The required owned large performance, kernel-residency/cold reporting, actual
60-second/mount isolation, legacy parity/fanout, SQLite failure/backup/reopen and
large browser checks are complete with evidence above. Warm repeated-query targets
pass. Cold Library refusals, startup cost, virtual-disk backing uncertainty and
unmeasured installed/auth-class production performance remain explicit limitations.

Human-document dispositions are create`docs/read-index-performance.md`, update
`docs/database-operations.md`, development, script catalog and document navigation,
configuration/server/MCP/discovery/security profile scoping, INV024 and ADR167.
All existing human pages, agent histories, technical IDs, licensing and provenance
are retained. Actual owned benchmark, namespace and built-browser recipes ran,
help/examples/links/anchors and parsed documentation contracts passed the gate.

DBR-010 is now the next eligible task. It owns final compatibility/rollback and
documentation acceptance, stage evidence reconciliation and current local delivery
policy. Deployment, live mount/NAS/security changes, publication/tags/images,
calendars, production conversion and installed acceptance remain separately
authorized operator actions. Later stage plans remain draft.
