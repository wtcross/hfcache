# DBR-001: Establish baseline and indexed-read contracts

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 1: Database-backed reads](../2026-11-10-plan-database-backed-reads.md) |
| Depends on | None |
| Owner | Primary implementation agent; read-only delegated audit |

## Outcome

Freeze the scope, compatibility boundary and measurable definition of responsive reads before changing persistence.

## Required context

`AGENTS.md`; `docs/agents/planning.md` and current selector; `docs/discovery.md`, `docs/api.md`, `docs/mcp.md`; `services/queries.py`, `services/catalog_queries.py`, `services/mcp_queries.py`; stage-1 read reference and documentation policy.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Inventory the actual read call graph, policy loading, auth/redaction and UI request composition. Identify filesystem/Hub work reachable from each proposed indexed surface.
2. Capture an owned baseline fixture and measurements; distinguish source observations from installed performance. Record existing failures without changing unrelated behavior.
3. Specify the indexed observation envelope, freshness states, catalog-generation semantics and legacy-profile contract. Select exact versioned REST routes and MCP read-schema compatibility.
4. Allocate the next unused ADR number; amend AD-12/discovery/query invariants only to permit the local derived index, not database job authority or NFS SQL.
5. Establish the canonical human documentation owners and a create/update/retain/retire inventory. Agree benchmark amendments explicitly rather than silently relaxing them.

## Acceptance criteria

- Every row of the read-surface matrix has an implementation seam, compatibility disposition and test owner.
- Proposed contracts distinguish observation time, SQL consistency and physical storage truth.
- Baseline artifacts and limitations are recorded without claiming production access.
- No application authority changes, plan-history deletion or speculative dependency selection occur.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update architecture/discovery/API/MCP contract sections and ADR rationale before relying on changed semantics. Record human-document owners in this task; keep the source inventory and timings in agent evidence.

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
| Unit | Contract/DTO negatives and existing baseline semantic fixtures. | passed | 43 DTO tests; 87 earlier combined semantic/DTO tests. Exact commands below. |
| Integration | Trace owned authenticated REST/MCP reads and metadata method counts. | passed | 36 responses; strict clients, semantic assertions, unchanged archive and zero operations; local source fixture, not NFS measurements. |
| Functional | Built Library -> exact detail -> files -> Integrity through real owned REST. | passed | browser-attempt7: 18 REST responses, no errors/CSP/unexpected requests, exact owned child cleanup. |
| Documentation | Check updated contracts, links/headings and disposition. | passed | 217 human documents / 29 helpers; exact handshake fields and early indexed-profile navigation; no removals. |
| Repository gate | `scripts/check.sh`; integrated stage acceptance retains strict web/build gate. | passed | Finalized package:10008 tests,52 deselected,1376.51s; build and all three wheel profiles pass. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated 2026-11-10 against `2488e71`, with no tracked changes or active plan.
Only supplied planning records are untracked; DBR IDs do not collide. This host is
the live writer with an NFS archive; all tests use owned local fixtures and no
production archive access. Baseline gate log: `.scratch/dbr-001/baseline-gate.log`.
Shared checkout has one writer; delegated audit and review were read-only.
All required package checks now pass. The next eligible task is DBR-002.

## Contract decisions and read-surface ownership

ADR167 is the next unused numbered record after ADR166; INV-024 is next after
INV-023. AD-12 and decision157 retain legacy fresh-byte behavior while explicitly
permitting separately versioned local indexed observations. No authority moves.
The strict DTOs live in `src/hfcache/read_models.py`; v1 transport types stay
untouched until the matching transport package. Exact routes and observation
fields are fixed in `docs/api.md#indexed-read-profile`. `/api/v2/read-profile`
will advertise `schema_version=2`, `profile="indexed"`, `read_schema_version=2`,
controller/archive UUID, target `default` and supported indexed capabilities;
it must not depend on collector/archive health. Legacy `/api/v1/capabilities`
remains unchanged. Indexed bootstrap explicitly names profile and read schema;
unsupported schema/client combinations refuse rather than fall back.

| Matrix surface | Implementation seam | Compatibility and test owner |
| --- | --- | --- |
| Library search/facets | new shared `services/indexed_queries.py`, combined `/api/v2/library` | DBR-006/008; existing catalog predicate and browser Library suites |
| Repository inventory/revisions | same indexed query service; normalized configured/retained state | DBR-006/007; `test_queries`, `test_api_reads`, MCP inventory suites |
| Details/files/cards | exact imported evidence plus separate bounded collections | DBR-004/006/008; card/query/repository browser suites |
| Current reference | imported current + matching retained identity | DBR-004/006/007; exact-reference and no-fallback regressions |
| Exact manifest | original bytes/digest and normalized files/dependencies | DBR-004/006/007; manifest paging/identity suites |
| Status/health | isolated observations, no live inspection in v2 | DBR-005/007; complete authenticated outage fixtures |
| Verification estimate | imported bounded estimate/assumptions or unavailable | DBR-004/007; estimate boundary regressions |
| Reports | original identities/headers and normalized entry collections | DBR-004/006/007; report and type-specific MCP suites |
| Fourteen MCP tools | existing narrow adapters select shared indexed services | DBR-007; allowlist/security/schema-2 and deterministic client suites |
| Operation lookup/readiness | retained command-control authority | No read-index replacement; existing regression suite |
| Managed configuration | retained guarded file workflow | No SQL authority; existing regression suite |

All nine existing metadata tool names and five catalog names were traced in the
read-only audit. Their seams are `api/app.py:execute`, `execute_catalog`,
`execute_mcp`, `execute_mcp_catalog`, with `api/mcp_reads.py` and
`api/catalog_mcp_reads.py` narrow adapters. Legacy filesystem work resides in
`services/queries.py`, `services/catalog_queries.py`, `services/mcp_queries.py`.
Every request currently reloads policy and scans through the common metadata
pool. Indexed executors must avoid those legacy helpers entirely; bootstrap and
boundary authentication must stay archive-independent. Current policy-secret
suppression applies before predicates/counts/cursors, not only final sanitize.
Imported policy versions are observations, not configuration-install authority.

SQL consistency is one short transaction; physical observations have distinct
domain timestamps. No usable generation is 503 initializing/unavailable; stale
usable rows are visibly qualified. Missing estimate/report evidence is unavailable,
not proof of no execution. Opaque generation/query/scope-bound cursors replace
request-time full projection hashes. Health version changes are independent.
Benchmark targets remain unchanged; no amendment is requested or assumed.

## Human-document disposition

Updated now: architecture AD-12, invariant register INV-024, discovery indexed
observations, API exact v2 read contract, MCP independent schema compatibility,
server ownership/profile boundary, ADR index, AD-12 and decision157 amendments.
Created ADR167 rationale; no human content removed or consolidated. The existing
legacy sections remain scoped to legacy; follow-on packages must update their
owners as implementations become available rather than relabel v1 as indexed.

Remaining document owners: DBR-002 creates a concise database-operations guide
and links it from server/operations/docs index; DBR-003 updates schema reference;
DBR-004/005 add ingest/freshness/rebuild operator procedures; DBR-007 updates
API/client/MCP/CLI examples; DBR-008 updates Library/details/troubleshooting;
DBR-009 updates development benchmark/outage procedure; DBR-010 reviews navigation,
remaining legacy-only scan advice and human journeys. README/docs index are
orientation owners, not new execution ledgers. Existing history, provenance,
licensing, ADR identities and configuration/job guides are retained.

## Validation attempts

- 2026-11-10, dirty baseline `2488e71`: initial `rtk uv run --locked --extra
  server --extra mcp pytest tests/unit/test_read_models.py -q` failed 1/15:
  missing Envelope fields prevented the intended no-generation validator from
  running. Corrected the test to supply a complete valid domain envelope.
  Repeat: **15 passed in 1.23s**; it now reaches the intended validator.
- Initial focused Ruff failed runtime annotation classification and one long
  line. Shared strict base and explicit runtime Envelope import fixed these;
  `rtk uv run --locked --extra server --extra mcp ruff check
  src/hfcache/read_models.py tests/unit/test_read_models.py` passes; formatter
  applied only those two files.
- `rtk uv run --locked --extra server --extra mcp python scripts/check-docs.py`:
  **passed, 217 human documents / 29 helpers**. Actual links, anchors and audience
  rules checked; no document removal or new script catalog exception.
- Baseline gate passed, log `.scratch/dbr-001/baseline-gate.log`. Launched
  before implementation edits; initial lock, formatting, lint, types and docs
  checks passed on baseline. Test collection predates new DTO tests; later
  source/docs mutations mean this is not a final candidate gate. Final package gate subsequently passed below; strict integrated gate remains
  required at stage acceptance.
- Semantic baseline plus new DTOs: `rtk uv run --locked --extra server --extra
  mcp pytest tests/unit/test_catalog_queries.py tests/unit/test_query_boundary.py
  tests/unit/test_mcp_queries.py tests/unit/test_read_models.py -q`: **87 passed
  in 3.06s**. These exercise literal search, variant conjunction, tags/provenance,
  exact manifest identity and existing filesystem boundary semantics.
- Full-project `rtk uv run --locked --extra server --extra mcp pyrefly check`:
  **0 errors** (30 suppressed, 70 warnings not shown).
- Actual authenticated owned REST/MCP baseline: `.scratch/dbr-001/audit-baseline/`.
  Exact command `rtk uv run --locked --extra server --extra mcp python
  .scratch/dbr-001/audit-baseline/measure.py`; procedure, original responses,
  snapshot and measurements retained in `summary.json`. First attempt failed
  import resolution before measurements (`attempts.json`); corrected local test
  import path. 21 REST reads plus MCP initialize and all14 tools; 28 configured/
  29 union repositories. Normal calls 200, MCP no tool errors; intentional missing
  exact pair 404/HFAPI007. Archive bytes/metadata snapshot unchanged except atime,
  zero operation records. Method counts are Python MetadataReader invocations,
  not OS syscalls or NFS RPCs. Timing samples have no warmup/quantile claim.
  Library8-request composition: 563 opens, 148 reads, 141639 source bytes,
  276.206ms serial aggregate. Detail8-request composition (including history):
  132 opens, 60 reads, 89090 source bytes, 122.533ms serial aggregate.
  Detailed raw samples are the retained source of measurement truth.
- Owned built-UI functional walk: **passed**, command `rtk node
  .scratch/dbr-001/audit-baseline/browser.mjs`. Accepted baseline manifest and
  failed attempts: `.scratch/dbr-001/audit-baseline/accepted-baseline.json`.
  Final `browser-attempt7/report.json` and four screenshots show Library3 rows
  (all8 REST calls complete), current exact SHA/publication/generation5 overview,
  Files & manifest with original README.md and Integrity unverified. Total18
  authenticated REST responses, all200; zero unexpected requests, CSP violations
  or page errors. Chromium closed and owned API child exited after SIGTERM.
  Built assets/synthetic bootstrap use the existing sourceFixture, while all
  domain values cross the real loopback REST boundary. This is not installed
  Caddy/Basic/NFS/production acceptance. Failed fixture-import, Unix-socket-length,
  stale-origin, incorrect selector and system-Python validation attempts remain;
  attempt6 passed but final facet pair was interrupted by navigation, so attempt7
  explicitly waited and owns the complete fan-out measurement.
- Additional strict validation of baseline successful REST responses uses
  ClientRead, and all14 MCP responses use MetadataRead. Semantic assertions
  verify same-variant filters,26 disabled unpublished results, historical labels,
  current_only exclusion and exact absence. `accepted-baseline.json` records
  exact procedures and artifact hashes. No archive mutation or operation occurred.

## Completion evidence

Completed 2026-11-10 on explicitly uncommitted `main` based on `2488e71`.
No later-stage files were implemented, and no publication or production action
occurred. The supplied draft bundle remains retained. Source/contract identity:
`.scratch/dbr-001/package-inputs.json`, SHA256
`478bc35d1c4b142035841445133e77d5ebc175b3fd4f66bd708055a3e1ef55eb`,
with all13 file hashes confirmed unchanged after the final gate.

- Baseline `rtk proxy bash -c 'scripts/check.sh >
  .scratch/dbr-001/baseline-gate.log 2>&1'`: **passed**,9965 tests /52 deselected
  in1389.08s, build plus locked base/server/server+mcp wheel installation checks.
  Log SHA256 `e992a7955542ea0b333322dfaccc8cf9ef2506f9ddc123a7f5b2041fe77a05d3`.
- Finalized package `rtk proxy bash -c 'scripts/check.sh >
  .scratch/dbr-001/package-gate.log 2>&1'`: **passed**,10008 tests /52 deselected
  in1376.51s, lock/sync/format/lint/types/documentation, source/wheel build and
  all three locked wheel-install/import/help/version profiles. Log SHA256
  `04ac1ea9e38da78894a67633d3610cad6559a8b06de4d581964d1a7d84381172`.
  Both gates explicitly omit web; neither is strict stage web/build acceptance.
- Focused contract tests43pass and semantic baseline87pass; exact commands and
  truthful failed attempts are retained above. Reviewer found float-Literal
  equality and missing promoted-generation provenance; exact-int and20 cross-state
  negative cases now prevent both. Later Ruff retries caught a magic literal,
  import ordering and a long diagnostic; final format/lint and full gate pass.
- Generated contract export check: matching audited sources. No browser bindings
  were hand-edited. `check-docs.py`:217human/29helpers, valid links/anchors.
- Actual source-fixture REST/MCP and built-UI walkthrough accepted as described
  above, including all14 MCP schemas, exact identity, provenance and fan-out.

Human dispositions and the per-surface implementation/test seams are recorded
above. ADR167/INV024 and AD-12/FW-01/decision157 amendments maintain the authority
boundary. No new runtime dependency or archive durable-format change occurred.
Strict stage web/build, real SQLite/outage/performance and matching indexed
transports remain mandatory in their later packages. No installed/production
acceptance is claimed. Separate rollout authorization remains required for
publication, deployment, live storage/security changes and calendar enablement.
