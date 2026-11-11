# Validation strategy and evidence

## Baseline and evidence rules

Use the live repository's pinned toolchain and `docs/development.md`. The source
baseline reviewed by this bundle is not a passing test result. No runtime test,
benchmark, NFS probe, migration or deployment has been performed by producing these
plans. All task validation starts `not_run`.

For every result record exact command/procedure, date, source revision or dirty-tree
identity, fixture/environment, outcome and artifact reference. Preserve failed
attempts and explain their resolution. `passed`, `failed`, `not_run` and
`not_applicable` are distinct; missing prerequisites are not a skip-based success.
Human documentation updates belong in the same tested change.

## Existing commands, not invented wrappers

```bash
uv sync --locked --extra server --extra mcp
scripts/check.sh
scripts/check.sh --require-web --with-build
```

The first provisions the full backend development extras. Run focused tests using
actual file paths discovered/created in the checkout, then the complete applicable
gate. The strict web/build gate is required at each stage's integrated acceptance
because all stages affect browser/API behavior or deployment. Do not claim a
backend-only gate validates the browser. Respect explicit dependency provisioning
and owned-browser requirements in `docs/development.md`.

Existing focused commands include:

```bash
uv run --locked --extra server --extra mcp python scripts/export-web-contracts.py --check
pnpm --dir web run check:wire
pnpm --dir web run test:unit
pnpm --dir web run test:component
pnpm --dir web run test:browser
uv run --locked --extra server --extra mcp python scripts/check-web-read-fixture.py
```

Regenerate contracts only through the existing export/generation workflow. New test
files or commands below are intended outcomes, not claims that those paths already
exist. Integrate them into the current suites/gate, preserving negative strictness,
coverage, browser ownership and report-validation policies.

## Test layers required per work package

**Unit:** state machines, schema/migration validators, query normalization, exact
identity, idempotency, ownership and permission decisions. Use deterministic clocks,
IDs and controlled failure injection. Parameterize malformed/unknown schema cases.

**Integration:** real SQLite files/connections and real transaction boundaries;
legacy temporary archive fixtures; service/adapters with auth; actual restart and
process boundaries where they matter. An in-memory SQL mock does not prove WAL,
backup, lock contention, crash windows or persistence.

**Functional:** production-built UI against the actual application in an owned
fixture, plus REST/API-backed CLI and MCP where affected. Use real Caddy/auth
fixtures for changed proxy/auth behavior rather than count a component mock as
installed acceptance. Retain keyboard, focus, mobile and accessibility coverage.

**Storage/platform:** disposable authorized NFS/cluster fixtures for actual semantics.
A local filesystem, fake CSI driver, static YAML rendering or mocked fencing result
cannot prove NFS export enforcement or node-failure safety. Keep live production
checks separately scoped; never mutate the real archive for test convenience.

## Stage acceptance matrix

| Stage | Essential evidence |
| --- | --- |
| 1 | Legacy/index parity at quiescent checkpoints; zero archive/Hub access on indexed requests; outage-isolated reads; bounded reconciliation; real query plans/performance; matching UI/API/MCP contracts |
| 2 | Atomic acceptance and configuration writes; lost acknowledgements; queue/attempt persistence; worker restart; safe publication reconciliation; migration/downgrade barriers; backup/restore; browser local storage unavailable |
| 3 | Two target fixtures, expected UUID checks, duplicate alias rejection, scoped failure and placement behavior; actual NFS validation separated from source fixtures |
| 4 | Overlap matrix, same-SHA deduplication, reference ordering, concurrent capacity reservations, maintenance isolation, stale-worker rejection and genuine publisher fencing |
| 5 | Reproducible rendered packaging, constrained permissions, real disposable-cluster lifecycle, database-volume exclusivity, target ownership under node failure, Caddy routes and migration/restore drills |

## Stage 1 benchmark specification

Create a reproducible synthetic corpus with 10,000 repositories, three retained
publications each, approximately 30,000 primary/auxiliary variants and at least
1,000,000 manifest file rows. Include configured-only, disabled, unmanaged,
partially observed and unsupported records, model/dataset name collisions, large
byte integers, Unicode search and repaired same-SHA publication instances.
This is a test dataset, not a statement of production scale. Record actual row
counts and serialized/storage size. Smaller deterministic subsets belong in the
ordinary unit gate; the large benchmark is a separate required acceptance artifact.

Use a documented local-SSD runner budget of four vCPUs and 8 GiB RAM where available.
Measure 20 concurrent readers during a bounded importer workload. After a declared
warmup, issue at least 1,000 representative measured requests per workload class.
Report p50/p95/p99, errors, returned bytes, SQL statement counts/query plans, request
fan-out, writer latency, CPU/RSS, WAL growth and index freshness. Also report
cold-start and cold-cache behavior separately. Compare the legacy path on an owned
representative fixture; do not extrapolate fabricated NFS timings.

Initial acceptance targets: p95 server-side first library page **including its
requested facets** at or below 200 ms, exact-detail/file page at or below 100 ms,
and no per-row SQL or archive-I/O request fan-out. Under a simulated blocked or
unavailable archive, indexed requests must remain bounded with no more than a
25% p95 regression against the same SQL workload and show stale/unavailable data.
These are proposed targets to validate, not measured claims. Any revision needs
explicit rationale and recorded approval, not a larger timeout to turn failure green.

Controlled-fixture freshness targets: completed local command changes visible in
indexed reads within five seconds of a successful refresh hint; missed-hint changes
discovered by periodic reconciliation within a configured 60-second observation
window plus the documented scan budget. Over-budget scopes must report degraded
freshness, not silently claim those bounds. Timers never authorize Hub access.

Assert the indexed request boundary mechanically: deny archive path opens/stats/
scandir and Hub client construction in query tests; use process/mount isolation for
an additional end-to-end read fixture. The legacy mutator may still need an NFS mount
in stage 1; prove the read subsystem cannot reach it rather than claiming the entire
process is already physically separated.

## Required failure drills

Exercise disk-full/write errors, corrupted and future DB schemas, interrupted
migrations, slow checkpoints, stuck collectors, SQL cancellation, failed refresh
notification, incomplete source walks and auth/secret rotation. Later stages add
crashes at every admission/publication checkpoint, duplicate worker messages,
restore to mismatched DB/NFS times, blocked cancellation and loss of publisher
ownership. Never satisfy these tests by deleting unknown state or weakening checks.

## Source completion versus deployment acceptance

Stage plans govern implementation and owned validation. A green source gate is not
production rollout, release publication or installed-host acceptance. Record source
completion and every environment-dependent hold separately. If a required source or
owned integration acceptance check cannot run, keep the relevant task blocked; do
not mark the stage accepted. Production checks require separate explicit authorization
and must never be smuggled into a test command. Stage 5 packaging can be source-ready
while a site-specific storage/fencing approval still blocks production deployment.
