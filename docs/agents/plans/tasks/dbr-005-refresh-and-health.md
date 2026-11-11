# DBR-005: Connect refresh hints and isolated health observations

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 1: Database-backed reads](../2026-11-10-plan-database-backed-reads.md) |
| Depends on | [DBR-004](dbr-004-validated-ingestion.md) |
| Owner | Primary agent with isolated command, health-source and integration worktrees |

## Outcome

Keep the read model useful after existing commands without coupling request latency to filesystem availability.

## Required context

DBR-004; `services/commands.py`, `api/runner.py`, existing command completion/report hooks, `server_config.py`; stage-1 freshness contract.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Add scoped post-command refresh hints for publish/repair/prune/purge, verification, supplemental metadata and managed configuration/tag changes, without changing their authority or terminal results.
2. Handle the non-atomic legacy-effect/hint gap explicitly: startup/periodic reconciliation discovers missed notifications and restores convergence.
3. Record collector heartbeat, queue pressure, domain observation times, last complete scan and classified failures in SQL. Keep these versions independent of catalog cursors.
4. Keep collector work out of HTTP/MCP worker pools; limit stuck processes and retries, back off on persistent errors and never silently multiply blocked NFS collectors.
5. Expose read-index health without scanning NFS or resolving Hub credentials. Existing mutation preflight continues to use live safety checks, not the cached observation.

## Acceptance criteria

- Successful owned commands are reflected within the documented hint budget; suppressed hints converge through reconciliation.
- NFS blockage does not exhaust the bounded request service or falsely report a healthy target.
- Refresh notifications cannot change command success/failure or launch new artifact jobs.
- Ordinary reads and UI Refresh never initiate reconciliation or contact the Hub.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update freshness/reconciliation operations and diagnostics references. Explain read-index health versus live storage readiness in human troubleshooting, not by exposing internal queue terminology in the main workflow.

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
| Unit | Test hint scope/coalescing, backoff, heartbeat freshness, missed-hint detection and independent generations. | passed | Real SQLite and runner suites, including review regressions. |
| Integration | Execute representative legacy commands against owned fixtures and verify eventual indexed updates with hints delivered, duplicated and lost. | passed | Actual authenticated sync and operation replay; four hint delivery variants; see exact evidence. |
| Functional | Exercise a blocked collector while continuously querying Library/status/MCP; record request health and stale labels. | passed for this package | Existing v1 catalog/status/MCP exercised alongside SQL-only stale health. Public indexed outage run remains blocked on indexed query/transport/UI packages and is required for stage acceptance. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed | 218 human documents, 29 helpers and browser provenance audit. No executable examples changed. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | Strict package gate exited 0 with 10,285 Python tests, full web and wheel checks. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated 2026-11-10 after DBR-004 passed the strict package gate. Work remains
uncommitted on `main` at `2488e71`. Reviewed INV-014/024, ADR115/153/167 and the
stage-1 freshness contract. ADR167 now records volatile command completion hints,
bounded retries and independent health/estimate clocks. The existing runner,
live preflight, managed configuration authority and receipt lifecycle remain.
One isolated writer owns the command callback, one owns bounded source probes,
and one owns actual command and transport integration tests. The primary
checkout owns SQL observation, scheduling, app wiring and documentation.

The package will exercise the blocked collector alongside existing authenticated
REST Library/status and MCP requests, and check stale labels through the new
SQL health service. The public indexed transport does not exist yet. The full
indexed Library/status/MCP outage test requires that transport and remains an
explicit integrated stage prerequisite.

Terminal command results now signal one in-memory slot after the original
terminal receipt is durable. The normal command lane emits bounded domain and
repository scope where actual outcome identities establish it. Unknown or broad
scope coalesces to `default`. The runner contains observer failure without
changing its result or starting work. Duplicate receipt observation does not
re-emit. Startup/periodic scans retain responsibility for external CLI, restores
and missed notifications. The next source scan still proves complete inventory.

Migration 4 keeps collector heartbeat, phase, pending count, failure streak and
local queue pressure separate from catalog selection. Bounded capacity and
estimate phases reuse the same source slot with independent time and work caps.
Successful probes retain observed time and generation. Failure preserves prior
evidence, marks the phase degraded and backs off. Estimates revalidate exact
retained references, manifests and verification provenance and use only payload
file metadata. SQL health remains available through source blockage and does not
start a scan. Current archive mutation readiness still uses live checks.

Human dispositions: updated `database-operations.md` for post-command refresh,
missed notifications and stale diagnosis; `server.md` for bounded retry and
phase reference; `schemas.md` for private health rows; `discovery.md` and
`web-ui/troubleshooting.md` for indexed Refresh and stale observations. ADR167
and INV-024 record the implementation contract. No executable human examples,
runtime dependencies, durable portable formats, history or licensing changed.

### Interim validation and failed attempts

- Isolated `rtk proxy env PYTHONPATH=src
  /home/tyler/Projects/hfcache/.venv/bin/python -m pytest
  tests/unit/test_read_hints.py tests/unit/test_runner.py -q` passed **31 in
  11.11 s**. Initial run passed 30 and failed one because the synthetic receipt
  route contained a suffix rejected by the actual receipt grammar. Corrected
  the fixture. The real callback reacquired the archive lock after the result
  became durable and callback failure preserved subsequent lane use.
- Isolated `rtk proxy env PYTHONPATH=src:.
  /home/tyler/Projects/hfcache/.venv/bin/python -m pytest -o addopts='' -q
  tests/unit/test_read_health_source.py tests/unit/test_read_ingest.py
  tests/unit/test_read_ingest_guards.py tests/unit/test_read_reconcile.py`
  passed **32 in 18.23 s**. The first assertion used a nonexistent layout
  component and passed 30 with one failure. The corrected exact manifest-path
  check passed 31 before the final response-cap/redaction regression.
- Isolated actual-layout command and transport integration passed **5 in
  9.99 s**. Authenticated syncs used real owned publications with a deterministic
  Hub fixture. Delivered, duplicated, suppressed and throwing hints all
  converged within five seconds, retained original current publication and report
  digest, replayed the same result and performed one download. The throwing case
  admitted a subsequent plan. While a source was held, authenticated v1 catalog,
  status and Streamable HTTP MCP requests ran through one metadata worker; SQL
  health retained the selected generation and reported stale with archive/Hub
  access denied for that health call. Public indexed transport still needs its
  integrated fixture. Full primary-checkout rerun is in progress.
- Full Ruff format and lint, Pyrefly (zero errors, 30 suppressed, 73 warnings
  hidden), `git diff --check` and documentation alignment (218 human documents,
  29 helpers) passed. The app-only audited source change required one Python
  pin and regenerated aggregate digest. IR comparison found only the aggregate
  `source_digest` changed. Python exporter and TypeScript `check:wire` pass.
- Integrated primary `rtk uv run --locked --extra server --extra mcp pytest
  tests/unit/test_read_health.py tests/unit/test_read_health_source.py
  tests/unit/test_read_hints.py tests/unit/test_read_refresh_integration.py
  tests/unit/test_read_reconcile.py tests/unit/test_read_ingest.py
  tests/unit/test_read_ingest_guards.py tests/unit/test_read_database.py
  tests/unit/test_runner.py tests/unit/test_read_database_api.py
  tests/unit/test_read_projection_schema.py tests/unit/test_wire_contracts.py
  -q --durations=10` passed **237 in 50.35 s**. Log SHA256
  `50d2d6fe921c798a543f9e900c17cca20485fe76d3f9ae959a45cac02c9fa55b`.
- Independent real SQLite review reproduced an estimate classified available
  after a failed catalog attempt, and a live staging phase losing its heartbeat.
  Storage observations now use catalog health from the same read transaction.
  Import checkpoints keep staging heartbeat within the normal cadence. An
  owned paused import advanced heartbeat while its old generation remained
  selected, then promoted after release. Corrected `rtk uv run --locked --extra
  server --extra mcp pytest tests/unit/test_read_health.py
  tests/unit/test_read_reconcile.py tests/unit/test_read_refresh_integration.py
  -q --durations=10` passed **10 in 17.29 s**. Log SHA256
  `6d98650aeea2906aadd5e0c95ab288c7dd834b4d930c07748cad7cca0cee5974`.
- Supplementary `rtk proxy env PYTHONPATH=src:.
  /home/tyler/Projects/hfcache/.venv/bin/python
  .scratch/dbr-005/optional-source-witness/witness.py` passed on the first owned
  attempt in **8.507414 s**. Real collectors and SQLite selected generation 1
  and observed both storage phases. An injected wait held the next estimate
  beyond its deadline. Capacity and estimate retained their prior values with
  stale labels, health heartbeat advanced, and one source slot stayed occupied.
  The blocked interval admitted 189 same-transaction SQLite health/storage/
  placement samples, median 2.393314 ms and maximum 6.288834 ms. The late result
  left the stored observations intact. Release let a queued exact configuration
  hint select generation 2 with the expected three repositories and fresh
  storage observations. These are controlled local timings. Evidence
  `.scratch/dbr-005/optional-source-witness/owned-nd8dcf1o/result.json`, SHA256
  `563f01cc380c416214db773cd681aece6d5a2f5f35abbb79aeeb410b21c718eb`.
- Strict package gate ran under `rtk proxy bash -c 'scripts/check.sh
  --require-web --with-build > .scratch/dbr-005/package-gate.log 2>&1'`.
  Handle `.scratch/dbr-005/gate-handle.json`. The 23 candidate paths are frozen
  in `.scratch/dbr-005/package-inputs.json`, SHA256
  `c3f0076abe362577fb126aacb4e27b5c2b6e84164909c8f02c7d7202da2327f0`.

## Completion evidence

Completed 2026-11-10. `scripts/check.sh --require-web --with-build` exited 0.
Python **10,285 passed, 52 deselected in 1,204.29 s**. Locked build and all three
wheel installation profiles passed. Web reported 3,811 unit, 4,171 combined,
16 built Chromium tests, actual 200% zoom and real HTTP/API React passed.
Wheel smoke passed 16 in 43.25 s. Gate SHA256
`63146d6f02503522248cc5a173a4964e92429e5c06b6f1b62dbd04364e32a042`.
All 23 candidate paths were rehashed and matched. `git diff --check` passed.
Delivery remains uncommitted at `2488e71`. DBR-006 is eligible. Public indexed
transport, full outage/performance evidence and installed rollout acceptance
retain their separate prerequisites.
