# DBR-006: Implement coherent indexed query services

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 1: Database-backed reads](../2026-11-10-plan-database-backed-reads.md) |
| Depends on | [DBR-005](dbr-005-refresh-and-health.md) |
| Owner | Primary agent with isolated Library, publications and reports worktrees |

## Outcome

Serve the complete indexed read matrix from bounded SQL queries while preserving discovery semantics.

## Required context

DBR-003 through DBR-005; `services/queries.py`, `services/catalog_queries.py`, `services/mcp_queries.py`, `services/card_queries.py`; `docs/discovery.md` and stage-1 read contract.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement repository inventory, revisions, refs/manifests, file/card/detail pages, report reads, cached verification estimates and status through narrow read-only query protocols.
2. Compose library rows and requested facets/counts/coverage in one short SQL snapshot; eliminate per-row query fan-out and whole-projection hashing on page reads.
3. Preserve exact same-variant filtering, distinct-repository facet counts, configured versus archived unions, historical tags and explicit unknown coverage.
4. Implement bounded generation-aware continuations and stable ordering with explicit stale-cursor errors. Keep read transactions out of streaming/wait loops.
5. Enforce current auth/redaction/projection safety, response budgets, immutable evidence identity and exact numeric serialization. A cache miss or schema error cannot invoke legacy scans.
6. Add dependency tripwires that fail if an indexed query opens/stats/enumerates archive paths or constructs a Hub client, including shared middleware dependencies.

## Acceptance criteria

- All indexed surfaces run with archive and Hub access denied.
- Quiescent normalized results match legacy fixtures except explicitly documented versioned observation fields.
- A page is internally consistent without claiming an atomic physical-storage snapshot.
- Large facets/file lists obey response/work budgets without silent truncation or fabricated empty success.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update discovery, schema and query-reference semantics, including pagination/freshness and logical-size caveats. Keep normal Library instructions focused on what users do and see.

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
| Unit | Use a parity matrix for Unicode, tags, same-variant predicates, scopes, repaired publications, cursors, redaction and integer bounds. | passed | 34 final indexed service tests plus prior focused integration evidence. |
| Integration | Run real SQL query/service tests with concurrent imports and query-plan/statement-count assertions. | passed | Real SQLite EXPLAIN, statement counts, parity and atomic promotion. |
| Functional | Walk multiple pages and exact publication details while the catalog changes; observe a bounded, honest stale-page response and restart. | passed for this package | Complete SQL service matrix with source denied and real old/new generation boundary. Public middleware and browser acceptance have later prerequisites. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed | 218 human documents, 29 helpers, and matching unchanged browser IR. No executable examples changed. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | Default package gate exited 0 with 10,319 tests, build and three wheel profiles. Generated web remains unchanged. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated after DBR-005 passed the strict gate. Reviewed INV-002/016/018/024,
ADR167 and the stage-1 discovery/freshness contract. Work stays uncommitted at
baseline `2488e71`. Three isolated writers own set-based Library, inventory and
publication detail, and report/health/estimate modules. Primary owns the
read-only query scope, redaction, bounded continuation, orchestration and
cross-surface tests. Transport and browser activation remain later work.

`IndexedQueries` is the single read-transaction and response-budget boundary.
Library uses one set-based catalog statement for search and requested facet panels,
plus its independent SQL observation read. Inventory uses one additional grouped
revision query per repository page where requested. Exact publication pages bind
target/type/ID/SHA/instance, preserving repair-grace manifest access and retained
card/reference rules. Reports seek by source filename and read exact ordinal
pages. Cached status/estimate use the same health snapshot; version facts are
captured at capability construction. No indexed method invokes a live fallback.

The request captures the in-memory visibility registry for fixed read-only SQL
predicates, excludes hidden membership before counting and rechecks the registry
before returning. Authenticated cursors bind normalized intent, effective page
size, selected generation and visibility scope. Public policy/curation versions
are scope-bound SHA-256 identities; exact original evidence retains source
digests. Exact withheld data yields a classified refusal.

Human dispositions: updated `api.md` with the Library/facet, exact manifest and
continuation shapes; `discovery.md` with whole-scope coverage and logical-size
meaning; `schemas.md` with exact collection evidence. ADR167 and INV-024 specify
and link the query capability. No executable human examples, portable formats, runtime dependencies,
historical documents or licensing changed.

### Interim validation and failed attempts

- Isolated catalog `rtk proxy env PYTHONPATH=src
  /home/tyler/Projects/hfcache/.venv/bin/python -m pytest
  tests/unit/test_indexed_catalog.py -q` passed **16 in 3.28 s**. Real natural
  EXPLAIN has one `MATERIALIZE matched`, publication PK, dataset format index,
  tag filter/PK and variant hydration. A single Library catalog statement serves
  all four requested facets with its search page. Unicode literal casefold,
  current/retained, same-variant and multi-page facets passed.
- Isolated `rtk proxy env PYTHONPATH=src:.
  /home/tyler/Projects/hfcache/.venv/bin/python -m pytest -o addopts='' -q
  tests/unit/test_indexed_repository.py tests/unit/test_read_ingest.py
  tests/unit/test_read_ingest_guards.py tests/unit/test_read_health_source.py`
  passed **35 in 14.49 s**. Grouped revision page takes two statements. Exact
  file page uses two indexed lookups and no temporary B-tree. Repair-grace
  manifests and large integers remain exact with archive/Hub denied.
- Isolated reports passed **4 in 1.57 s**, including true filename keyset,
  entry ordinal, verification-only and stale storage evidence. The first four
  fixture failures came from a nonexistent catalog completeness attribute.
  Corrected the fixture to use the three actual domain flags.
- First integrated matrix passed seven and failed one in 7.82 s because the
  preliminary repository query did not attach requested grouped revisions.
  The corrected version matches the legacy grouped rows in one additional
  SQL statement. The next combined integration passed 13 in 2.92 s.
- Primary `rtk uv run --locked --extra server --extra mcp pytest
  tests/unit/test_indexed_catalog.py tests/unit/test_indexed_repository.py
  tests/unit/test_indexed_reports.py tests/unit/test_indexed_queries.py
  tests/unit/test_read_ingest.py tests/unit/test_read_health.py
  tests/unit/test_read_database.py tests/unit/test_catalog_queries.py
  tests/unit/test_mcp_queries.py -q --durations=10` passed **172 in 24.89 s**.
  Log SHA256 `8abe1b8517b27f8db83ca9e1b026e5ea14f211e7a6c4c62b412510c5e83e4786`.
  The real fixture withdraws its archive root and denies metadata/filesystem
  access and Hub construction while walking the complete service matrix.
  Concurrent staged promotion leaves the old page readable until commit; the
  old token then refuses and a fresh page selects the new generation.
- Independent real SQLite review reproduced cursor aliasing when a registered
  literal collapsed normalized filter keys, and raw observation UUID exposure
  after that exact UUID was registered. The cursor now uses a keyed binding to
  complete normalized intent and observation provenance is withheld as a unit
  if unsafe. Review also found stale catalog detail/variant queries returning a
  live-looking 404. Stale or refresh-pending lookups now classify unproved
  absence as unavailable. Hidden publication IDs are excluded from visible
  coverage and revision paging. Inventory summaries with withheld exact member
  evidence refuse. A fixture initially passed 33 and failed one in 8.83 s
  because it accessed a nonexistent `RequestError.code`; the check now reads
  the structured problem. Final `rtk uv run --locked --extra server --extra mcp
  pytest tests/unit/test_indexed_catalog.py tests/unit/test_indexed_repository.py
  tests/unit/test_indexed_reports.py tests/unit/test_indexed_queries.py -q`
  passed **34 in 7.64 s**. Log SHA256
  `08f111ab1d45f46e0afb8cbfb9ebc813569cea1f56e47e7be104d315596a62bd`.
- Full Ruff, Pyrefly (zero errors, 30 suppressed, 73 warnings hidden),
  `git diff --check`, documentation alignment (218 human/29 helpers) and the
  unchanged Python browser IR exporter check pass.
- Supplementary `rtk proxy .venv/bin/python
  .scratch/dbr-006/query-plan-witness.py` used 258 owned placements, 205 retained
  publications and 128 technical observations. Search, facet and both Library
  workloads used two SQL statements each, including health. Nine warm sequential
  samples had medians 28.423 ms search, 26.158 ms facet, 45.166 ms Library and
  53.213 ms technical Library. The archive was withdrawn and source tripwires
  denied archive and Hub access. Natural plans use the publication PK and
  dataset/tag indexes, materialize the shared match set once, and reveal a
  technical candidate auto-index and temporary sorting/grouping. These costs
  need the stage's required large concurrent measurement. This small fixture
  supplies neither large-corpus nor installed performance acceptance. Exact
  SQL, plans, limits and timings `.scratch/dbr-006/query-plan-witness.json`,
  SHA256 `3bce2a0fb9bc9914c4f1a8bd3ca39f202424d7c238d3f66f0106a054e855a243`.
- Required `rtk proxy bash -c 'scripts/check.sh >
  .scratch/dbr-006/package-gate.log 2>&1'` passed. The 16 candidate paths are in
  `.scratch/dbr-006/package-inputs.json`, SHA256
  `1876f070ae36c1a3e68dfe6c5b1409801d51ff1a6870f5b000d4bc50cd982699`.
  Its original handle remains in `.scratch/dbr-006/gate-handle.json` as evidence.

## Completion evidence

Completed 2026-11-10. `scripts/check.sh` exited 0 with **10,319 passed,
52 deselected in 1,209.71 s**, lock/format/lint/type/documentation checks, build
and three locked wheel installation profiles. Gate SHA256
`bd8c1321ff7f3a3ed80a20bf5f24caa0044c085bca664a2257e116293fc44e3a`.
All 16 candidate paths were rehashed and matched. `git diff --check` passed.
The unchanged browser exporter matches audited source. This private package's
gate omits browser acceptance. Delivery remains uncommitted at `2488e71`.
DBR-007 is eligible. Public middleware/CLI/MCP/built-UI and the required large
concurrent performance/outage measurement remain stage prerequisites.
