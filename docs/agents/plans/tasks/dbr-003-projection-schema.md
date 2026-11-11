# DBR-003: Build the target-aware projection schema and indexes

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 1: Database-backed reads](../2026-11-10-plan-database-backed-reads.md) |
| Depends on | [DBR-002](dbr-002-sqlite-lifecycle.md) |
| Owner | Primary agent; isolated delegated validation as needed |

## Outcome

Represent current query semantics relationally without committing to new write authorities.

## Required context

DBR-001/002; `identity.py`, `catalog_models.py`, `catalog_query_models.py`, `manifests.py`, `reporting.py`; `docs/discovery.md`, `docs/schemas.md`; logical model in architecture-and-authority.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Model one adopted target, repository/upstream identity, configured intent snapshots, placements, revisions and exact publication instances with foreign keys and uniqueness constraints.
2. Add tags with current/last-observed provenance, file/dependency rows, eligible variants, extraction coverage, card/report observations and verification evidence bound to publication identity.
3. Store imported policy/curation versions and separate catalog/health generations; retain original immutable evidence headers/digests. Do not create executable job records in this stage.
4. Index target/type/repository/current-publication joins, tag predicates, variant eligibility/filter fields and page ordering. Preserve Unicode casefold search and exact byte integers.
5. Create deterministic fixtures for repaired same-SHA instances, unmanaged and disabled entries, unknown metadata, name collisions and multiple target IDs even though only the adopted target is enabled.

## Acceptance criteria

- Model/dataset name collisions, same-SHA repairs and target-specific publications remain distinct.
- Deleting derived membership cannot cascade into payload or historical-evidence deletion.
- Query plans support intended joins without per-row filesystem or SQL lookup loops.
- Unsupported/incomplete metadata remains explicitly queryable rather than coerced into a successful default.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update the schema and discovery references with identity/coverage meaning. Keep SQL-specific internals in a human developer reference, not the Library getting-started path.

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
| Unit | Constraints, source normalization, foreign keys, exact large integers and instance binding. | passed |153 focused tests across projection and lifecycle; exact commands/results below. |
| Integration | Real migrated/reopened SQLite, indexed plans and stored evidence reconstructed from validated source. | passed |Nine indexed representative plans; target, SHA-instance and durable evidence cases. |
| Functional | Bounded placement page through the actual data-service boundary. | passed |Four placements in two SQL statements; configured/disabled/unmanaged/unknown and explicit invalid selection refusal. |
| Documentation | Schema/identity/freshness reference, invariants and operator links. | passed |218 human documents/29 helpers; human guides retain short common workflow. |
| Repository gate | `scripts/check.sh`; no public/generated web shape change in this package. | passed | Exit 0, 10,226 passed, 52 deselected, sdist/wheel and three locked installation profiles. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated 2026-11-10 after DBR-002 passed its exact strict web/build gate.
Worktree remains uncommitted on `main` at `2488e71`; preserve supplied draft stages.
Shared checkout had one source writer; parallel schema tests were written in an
isolated worktree and reviewed before copying. Read-only reviews did not edit
tracked source or access production data, mounts, managers or images.

`read_projection_schema.py` is migration2; migration1 checksum remains unchanged.
Normalized target, upstream/repository, placement, configured intent, tags, exact
revision/publication, files/dependencies, extractor coverage, variant/format,
card/report/verification evidence and health tables have scope-qualified keys.
Only adopted `default` is enabled; disabled `shadow` is an identity fixture, not
another configured share or new API capability. Publication evidence binds the
original endpoint; configured endpoint drift does not split one type/ID placement
or rewrite old provenance. Same-SHA repair preserves generation and creates a new
publication instance; current and retained references preserve their own observed
update times. Derived membership deletion never removes immutable evidence.

`read_projection.py` validates and splits bounded immutable metadata from original
bytes. Manifests use exact digest, header and file/path or dependency/ordinal rows.
Unbounded bytes and publication ordering ordinals use canonical decimal TEXT, not
SQLite REAL/JSON numeric conversion; variant sizes stay signed64. Explicit source
binding validates observation variants/member paths/digests and inert cards;
report identity and original ordinal arrays retain canonical filename order.
Selected generation is read from one SQL snapshot with a ready/scope check; a
mismatched pointer or missing tag provenance refuses instead of yielding empty
success. Active catalog selection is monotonic; independent health updates do not
change its identity. SQLite temp storage is set/read back as MEMORY so queries
cannot spill to a network `TMPDIR`. Nothing here opens archive files or Hub, creates
jobs, or changes file/operation authority. Collection and public transports remain
owned by their eligible later packages.

Human dispositions: added the private schema section to `docs/schemas.md`, updated
identity/coverage pointers in `docs/discovery.md`, effective temporary-storage
setting in `docs/server.md`, and linked enforcement in INV-024 and ADR167. Existing
AD-12 and AD-13 authority and repair decisions remain unchanged; ADR167 supplies
the projection-specific constraints. No additional ADR ID, runtime dependency,
portable artifact version, human content removal, or licensing/provenance change.

### Evidence and failed attempts

- Final focused `rtk uv run --locked --extra server --extra mcp pytest
  tests/unit/test_read_projection.py tests/unit/test_read_projection_schema.py
  tests/unit/test_read_database.py tests/unit/test_read_database_api.py -q`:
  **153 passed in7.72s**. Earlier integrated118passed in6.68s, then147passed in
  7.61s and149passed in7.51s as regressions were added. Real files use the selected
  SQLite3.53.1 and local storage. Actual migration1→2 retains controller/lock
  identity and initial absence. Fixture checks retained/current collisions,
  evidence after cleanup, archive/target boundaries, exact `2**63+1` bytes and
  known/unknown/partial observations. Lifecycle-only synthetic generation mutation
  tests deliberately pin migration1; separate latest-schema tests exercise
  migration2 and all selection constraints. Application startup tests use latest.
- Isolated schema tests33passed in2.89s after correcting an early fixture SQL
  placeholder count. Initial source type check caught use of the durable parser
  for supplemental record classes; switched to their canonical bounded parser.
  Initial DDL lint found13 overlong lines, reformatted before checksum acceptance.
- Read-only review reproduced invalid decoded surrogate, exponent overflow
  silently serializing as null, selected empty generation renumbering and SQLite
  length/GLOB accepting a NUL suffix. Added UTF-8/finite scalar checks, selected
  generation primary-key protection and runtime scope join, and explicit NUL
  rejection in identity/decimal checks. Actual regression fixtures now refuse
  each, including a deliberately dangling selection; no failed case claimed green
  on its original source. Source read error is classified, not an empty page.
- Owned plan witness: `rtk uv run --locked --extra server --extra mcp python
  .scratch/dbr-003/observe-plans.py`. Nine natural SQLite EXPLAIN plans use expected
  type/ID, scope, retained/publication, tag, variant, file/report page indexes;
  no temporary B-tree for these nine representative plans. Actual placement page
  renders four identities in two SQL statements. Query text, bindings, plans,
  runtime and results in `.scratch/dbr-003/query-plan-fixture/evidence.json`, SHA256
  `3b53aa079cb59eacdfa2e8b482098d44396bd4bbed6fa713896accc59fce1fc5`.
  This small source fixture proves structure and scope, not latency/scale, outage
  isolation of later transports or installed acceptance.
- Ruff format/lint, full Pyrefly0errors (30 suppressed,71 warnings not shown),
  `git diff --check`, and `rtk uv run --locked --extra server --extra mcp python
  scripts/check-docs.py` pass (218 human documents and 29 helpers). The checker
  also passed after clarifying that normalized JSON preserves integer values.
  Python browser exporter `--check` matches audited sources; no generated/public
  web wire change. No new browser checks specific to this private schema. No
  executable human examples were added or changed.
- Required package gate: `rtk proxy bash -c 'scripts/check.sh >
  .scratch/dbr-003/package-gate.log 2>&1'`. Exact12 candidate source/test/doc
  hashes `.scratch/dbr-003/package-inputs.json`, SHA256
  `d37cca3cfe24f5a988f6978d28c5796487ea6d76c011a40c35e06b529a6258c1`.
- Independent evidence review tightened three refusal tests after the gate had
  passed that suite. Fresh inserts now exercise the publication and card foreign
  keys and the file-size decimal check directly. `rtk uv run --locked --extra
  server --extra mcp pytest tests/unit/test_read_projection_schema.py -q` passed
  **43 in3.79s** after the final change. Two intermediate candidates passed the
  tests but failed lint (ISC004 and E501, then E501). Focused format and lint
  passed after the correction. The gate's application source is unchanged. The
  separately checked files are `tests/unit/test_read_projection_schema.py`, SHA256
  `5373098eb6e9cadc2ac38817c62075926aa12cce873c16f681f31da1819a1601`, and
  `docs/schemas.md`, SHA256
  `cbbe0c6fa105c32b5728123e84074fd6e7834eff311c0c1035af94125d3c7f7f`.
  The post-review manifest `.scratch/dbr-003/final-package-inputs.json`, SHA256
  `13d56f8b28aac079baf279fcf905cdba8660ca4ae29988fd9f03b609a5f345ff`,
  confirms the other ten inputs remain byte-identical to the gate candidate.

## Completion evidence

Completed 2026-11-10. The package gate exited 0. Python 3.14.6 and pytest 9.1.1
reported **10,226 passed, 52 deselected in 1,177.17 s**. Lock check, full format,
lint, types and documentation alignment passed. The sdist and wheel built and
all three locked wheel installation profiles passed import, help and version.
Gate log SHA256 `fb2f7ed51f471eed6a9b5c9bbd8211c805f4bd26692370d767353f36a81e9278`.
All 12 post-review inputs were rehashed and matched the final manifest. The
package gate omitted web by design. The strict web/build gate and installed
rollout acceptance have separate evidence requirements. DBR-004 is eligible.
