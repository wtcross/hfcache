# DBR-004: Implement validated import and bounded reconciliation

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 1: Database-backed reads](../2026-11-10-plan-database-backed-reads.md) |
| Depends on | [DBR-003](dbr-003-projection-schema.md) |
| Owner | Primary agent with isolated implementation and test worktrees |

## Outcome

Create and refresh a usable projection without turning partial scans or outages into deletion evidence.

## Required context

DBR-003; `metadata.py`, `catalog_inventory.py`, `catalog_storage.py`, `services/queries.py`; current manifest/card/report validators; stage-1 ingestion and migration references.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement a bounded collector using existing safe readers/validators. Isolate it from request executors; communicate validated bounded import units to the sole SQL owner.
2. Establish coherent import scope through documented source ownership or revalidation. Stage rows in an unselected generation and promote only validated complete import units.
3. Import configuration snapshots, inventory/refs/manifests, technical/card observations, verification summaries and immutable reports while retaining provenance and original identity.
4. Add startup and periodic reconciliation with per-domain checkpoints, work/byte/time bounds and explicit incomplete results. No Hub calls, archive writes or initialization are permitted.
5. Remove current memberships only with positive retirement evidence or a complete coherent scope scan. Preserve last-known rows on absent mount, malformed source, timeout or budget exhaustion.
6. Make rebuild/restart idempotent, retaining the prior visible projection until the replacement is proven; classify excluded corrupt records without masking coverage.

## Acceptance criteria

- A killed importer never exposes a half-built catalog as complete or erases previously visible rows.
- A failed/partial walk cannot imply that repositories, publications or reports disappeared.
- All indexed metadata surfaces have a bounded ingestion source and truthful freshness/coverage state.
- The collector cannot write to legacy archive/control authority.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Create/update the operator import/rebuild procedure, expected progress and incomplete-data troubleshooting. Explain that rebuilding the read index does not repair artifacts or raise verification confidence.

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
| Unit | Test source validation, scan-completeness rules, generation promotion and positive-deletion requirements. | passed | 274 focused tests and six additional SQLite guard cases. |
| Integration | Import actual temporary legacy layouts, interrupt every batch/promotion boundary, restart and compare exact identities/digests. | passed | Ten child process exits and reopens, with exact selected file/publication/report evidence. App lifespan schedules startup and periodic work. |
| Functional | Block or remove access to the owned archive fixture during a scan and demonstrate that existing indexed reads remain usable and stale, not empty. | passed | Actual archive rename during collection and independently held source deadline both preserve prior SQL results and unavailable health. Public indexed transport is a later package. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed | 218 human documents, 29 helpers, and configuration reference parity. No executable human examples changed. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | Attempt 1 failed the source audit. Strict corrected attempt 2 exited 0 with 10,250 Python tests, full web and wheel checks. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated 2026-11-10 after DBR-003 passed its package gate. Baseline remains
`2488e71` with all stage-1 changes uncommitted. Reviewed INV-024, AD-12, AD-13,
and decision 167. The decision now specifies coherent read-only source
revalidation, an isolated one-slot collector, and atomic selected membership
including reports. Existing archive formats, mutation exclusion and consumer
verification authority remain authoritative. Source collection, scheduler and
owned tests use separate worktrees. The primary checkout owns SQL promotion
and canonical documentation. Initial validation is pending.

The collector witnesses the opened root's mount ID, sentinel and source scope.
Production uses the exact configured NFS mount. The owned layout tests explicitly
substitute a local source and retain mount-ID stability, device and no-follow
checks. The collector takes no archive mutation lock, opens no artifact content,
and calls no Hub or SQL. It revalidates file and directory identity, observed
absences and exact installed policy bytes. Committed grace predecessors require
bound journal/retirement/repair evidence and have no current or retained membership.
Unresolved transactions and mandatory-source failures leave selection untouched.

Migration 3 adds generation-scoped report selection, import fingerprints and
per-domain/per-record failure evidence. It leaves accepted migration checksums
unchanged. Batches commit into an unselected generation; the final transaction
checks placement, publication and evidence counts and changes selection.
Incomplete optional observations carry forward matching older evidence and
original times. An unchanged valid source refreshes clocks without a new
generation. A failed stage leaves immutable evidence intact and its derived rows
are reclaimed in bounded batches on retry. The coordinator checks cancellation
and the local deadline between writes. Reports never become visible just because
their immutable evidence was staged.

Human documentation dispositions so far: updated `database-operations.md` with
the common import/restart and stale/incomplete troubleshooting workflow;
`server.md` with bounded source and SQL settings; `schemas.md`, `discovery.md`,
INV-024 and ADR167 with scope, failure and visibility guarantees. No existing
human page, example, historical record, provenance or licensing was removed.

### Interim evidence and failed attempts

- Owned source worktree `rtk proxy env PYTHONPATH=src
  /home/tyler/Projects/hfcache/.venv/bin/python -m pytest
  tests/unit/test_catalog_storage.py tests/unit/test_read_projection.py -q`:
  **85 passed in 3.73 s**. Real layout probes exercised source mutation, malformed
  optional evidence, wrong mount or device, bounds, and committed repair grace.
- `rtk uv run --locked --extra server --extra mcp pytest
  tests/unit/test_read_projection_schema.py tests/unit/test_read_database.py -q`:
  **121 passed in 11.77 s** with migration 3 and the writer byte-budget refactor.
- Isolated ingest suite first passed 13 and failed one in 2.40 s. The crash
  harness copied a database and owner-lock file to a different inode, and the
  database correctly refused it. The corrected fixture opens each owned
  database at its original inode. It then passed 14 and failed one in 13.66 s:
  pre-promotion cancellation set in the checkpoint could reach promotion.
  A second cancellation check fixed this. The next candidate passed all 15
  in 14.63 s and exercised ten process exits before/after staging, each of
  three batches, and promotion. Final integrated rerun remains required.
- Latest isolated actual-layout run passed 16 in 13.39 s, including positive
  repair-grace evidence and cancellation classified as HFAPI009. The first
  grace fixture attempt passed 15 and failed one in 12.99 s because its nested
  verification timestamp disagreed with the manifest timestamp. Fixed the
  owned fixture without relaxing validation.
- The new real SQLite scheduler tests passed 2 in 6.42 s on their first run.
  A subsequent combined run passed 112 and failed one with HFAPI023 during
  concurrent reader/writer directory validation. Interleaved `scandir` calls
  on a shared directory descriptor reproduced a missing mandatory entry; each
  call now opens its own description relative to the held directory. Original
  output and deterministic witness are retained in the runtime worktree under
  `.scratch/dbr004-runtime-checks/`. The witness log SHA256 is
  `8df8d5de34f62636ca33ef7212ee31b1d30ca70bc06339e168338f2e118596f3`.
- Independent real SQLite review reproduced configured tag provenance carried
  into a corrupt unmanaged tag view, promotion admitted after a submit delay
  past the local deadline, and stale cleanup that could remove selected rows.
  The corrections require prior last-observed tag provenance, propagate the
  absolute deadline to the sole SQL writer, mark inactive generations failed
  before cleanup and compare the controller pointer before promotion. Earlier
  type checking found an invariant dictionary annotation and an overridden
  reader method signature. The corrected full Pyrefly run passed with zero
  errors (30 suppressed, 72 warnings hidden).
- Integrated `rtk uv run --locked --extra server --extra mcp pytest
  tests/unit/test_read_ingest.py tests/unit/test_read_reconcile.py
  tests/unit/test_read_database.py tests/unit/test_read_database_api.py
  tests/unit/test_read_projection.py tests/unit/test_read_projection_schema.py
  tests/unit/test_docs_config_contract.py tests/unit/test_api_adversarial.py -q`:
  **274 passed in 41.74 s**. Log SHA256
  `acdbe9b9c3a3e6dfd5409e3f5e9563644e1c37127afe4da756951cc31773ee7e`.
  Before the final type-only/interface correction the seven-suite predecessor
  without `test_api_adversarial.py` passed 198 in 26.64 s. The separate guard
  suite passed six cases in 1.73 s on the isolated candidate. The primary
  `rtk uv run --locked --extra server --extra mcp pytest
  tests/unit/test_read_ingest_guards.py -q` passed six in 3.07 s.
- `rtk uv run --locked --extra server --extra mcp python scripts/check-docs.py`
  passed 218 human documents and 29 helpers. Full Ruff format and lint and
  `git diff --check` passed. No runtime dependency or portable artifact format
  changed. The strict web/build gate is still required for integrated stage
  acceptance.
- Owned real Uvicorn/loopback command `rtk proxy env PYTHONPATH=src:.
  /home/tyler/Projects/hfcache/.venv/bin/python -B
  .scratch/dbr-004/loopback-outage/scenario.py attempt2` passed. A real rename
  withdrew the local fixture while its periodic source observation ran. Health
  changed `available → unavailable → available` (generations 2/3/4). An external
  read-only SQLite connection saw generation 1, the same two exact publications
  and reports, and the same reconciliation time throughout outage. Startup to
  available took 1,726.049 ms, rename to unavailable 23.773 ms, restore to available
  2,005.067 ms on a 2 s interval, and service drain 214.396 ms. Authenticated
  HTTP `/api/v1/version` responded 200 before/during/after; unauthenticated 401.
  This checks the real service lifecycle and SQL visibility, not public indexed
  request latency or production acceptance. The first attempt is excluded
  because startup attempted read-only validation of the default intent companion
  `/run/hfcache/hfcache.lock.intent`. Open outcome is unknown. No job, mutation
  or live archive read was invoked. The retry redirected and verified all locks,
  configuration, state, socket and archive paths before startup. Accepted
  evidence `.scratch/dbr-004/loopback-outage/accepted.json`, SHA256
  `377f2fb35940dfa8b437aa1a2903d1d544782bd8f76617fd868a72e61963f3bf`.
- Collector-only authority witness `rtk proxy bash -c 'PYTHONPATH=src:.
  .venv/bin/python -B .scratch/dbr-004/audit-read-only-collector.py'` passed.
  A subprocess audit hook refused write-capable opens, filesystem mutation,
  `flock`, SQLite connections, socket creation and process launch during the
  actual owned scan. Two repositories and two reports validated in 14.352 ms
  with 1,016 read-only opens and eight directory listings. The local fixture
  measures collector behavior only. Log SHA256
  `c8f7d2ac92d979bed47c4ba650826153205f547e3be1cd19adf2693453d85bab`.
- Package gate attempt 1, `rtk proxy bash -c 'scripts/check.sh >
  .scratch/dbr-004/package-gate.log 2>&1'`, exited 1 with **10,231 passed,
  8 failed, 11 errors and 52 deselected in 1,175.95 s**. The 24 new ingest and
  scheduler tests passed. The first browser wire refusal identified the
  unrefreshed audited `hfcache.metadata` pin and prevented other wire tests from
  reaching their intended checks. The failed log is retained as
  `.scratch/dbr-004/package-gate-attempt1.log`, SHA256
  `31781ef91af4721337bf56ba2254df8944d5341971e704f2bdd6abb428c17291`.
  The 18 original frozen paths are `.scratch/dbr-004/package-inputs.json`,
  SHA256 `c6e8ea0d72aadec6776551267c03264522f49e26d2098ade1448931509ce589f`.
- Independently reviewed metadata listing, server settings and lifespan diffs.
  Existing card validation, bootstrap fields and TypeScript decoder rules are
  unchanged. Updated three reviewed Python source pins, the card and bootstrap
  TypeScript context pins and regenerated. IR `definitions`, `operation_results`,
  `routes` and `schema_version` compare equal. Only two audited context hashes
  and the aggregate source digest differ. Generated TypeScript differs only in
  its digest. Python exporter `--check`, TypeScript `check:wire` (179 definitions)
  and `git diff --check` pass. Direct recheck `rtk uv run --locked --extra server
  --extra mcp pytest tests/unit/test_config_wire.py tests/unit/test_web_wire_corpus.py
  tests/unit/test_web_wire_integration.py tests/unit/test_wire_contracts.py -q`
  passed **76 in 16.51 s**.
- Corrected strict gate ran under `rtk proxy bash -c 'scripts/check.sh
  --require-web --with-build > .scratch/dbr-004/package-gate-attempt2.log 2>&1'`.
  Handle `.scratch/dbr-004/gate-handle.json`. All original 18 inputs were rehashed
  and matched. Attempt 2 adds four reviewed wire provenance files. The 22 paths
  are frozen in `.scratch/dbr-004/package-inputs-attempt2.json`, SHA256
  `fffde878e54a5b11304d318c77eb70b3ff06c05a30179ebabd6812b8289f3410`.

## Completion evidence

Completed 2026-11-10. Corrected `scripts/check.sh --require-web --with-build`
exited 0 with **10,250 Python tests, 52 deselected in 1,189.41 s**. Locked build
and base/server/server-plus-MCP wheel profiles, 3,811 web unit tests, 4,171 combined
web tests, 16 built Chromium tests, actual 200% zoom, real HTTP/API React and
16 wheel smoke tests (49.44 s) passed. The log SHA256 is
`1e180ebeb625e141556579edc8d278c0c105e2ce9733e31c11e171038f98ac92`.
All 22 final candidate paths were rehashed and matched the gate manifest.
`git diff --check` passed. Delivery remains uncommitted at baseline `2488e71`.
This package establishes source and owned service ingestion evidence. It does
not establish indexed public transport, installed Caddy/Basic or production
rollout acceptance. DBR-005 is eligible.
