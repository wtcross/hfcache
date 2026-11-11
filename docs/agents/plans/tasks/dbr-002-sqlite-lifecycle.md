# DBR-002: Implement local SQLite ownership and migration lifecycle

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 1: Database-backed reads](../2026-11-10-plan-database-backed-reads.md) |
| Depends on | [DBR-001](dbr-001-read-model-contracts.md) |
| Owner | Primary agent; read-only runtime review delegated |

## Outcome

Provide a small, bounded persistence foundation with explicit ownership, durability and compatibility checks.

## Required context

DBR-001 contract; `src/hfcache/server_config.py`, `api/lifecycle.py`, `api/app.py`; current local-state permission conventions; architecture constraints C1–C2; sources S1–S4.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Add a controller-owned database service and dedicated serialized write queue. Use explicit transactions and bounded read connections with parameterized SQL; do not perform I/O-heavy work in request threads.
2. Add explicit server read-index configuration and protected local state-directory validation, including sidecars, symlink/ownership/mode rules and rejection of unsupported network filesystems.
3. Verify actual SQLite runtime/fix baseline in supported built images; read back WAL, foreign_keys, synchronous and busy settings. Keep checkpoint ownership and long-reader monitoring bounded.
4. Add versioned/checksummed forward migrations, schema/application identity and fail-closed future-schema behavior. Migrations run under single ownership, not per request or from every web process.
5. Implement clean startup/shutdown and classified disk-full/permission/busy errors. Preserve uncertain files; do not automatically reinitialize unknown state or an archive.

## Acceptance criteria

- A second controller/migration owner is refused; read queries cannot enqueue arbitrary mutation SQL.
- Interrupted migrations leave a known recoverable state and never silently accept an unknown schema.
- The linked runtime and effective database settings are observable without exposing secrets.
- Existing base reader and legacy installations remain supported without an unnecessary database dependency.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update server configuration and database-operations guidance with local storage requirements, startup/refusal states and runtime verification. Add a focused ADR only for actual new architectural choices.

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
| Unit | Strict configuration, paths, identity/checksums, SQL/byte/time bounds and error classifications. | passed | Combined focused288 tests; exact command and red attempts below. |
| Integration | Real on-disk SQLite, competing processes, WAL snapshots/pressure, disk-full, migration crash and restart. | passed | `tests/unit/test_read_database.py`; source tests also prove refused future WAL preserves durable bytes. |
| Functional | Owned legacy/indexed start/stop/restart, explicit initializing/unavailable and denied archive setup. | passed | Real app ASGI and three Uvicorn loopback processes; exact evidence below. |
| Documentation | Operator setup/recovery, configuration and invariant/ADR alignment. | passed |218 human documents/29 helpers; config defaults/bounds and examples checked. No content removed. |
| Repository gate | `scripts/check.sh --require-web --with-build` because audited wire contexts changed. | passed | 10158 Python tests; 3811 browser unit/4171 combined; built Chromium/zoom/real API;16 wheel-smoke tests. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated after DBR-001 passed10008tests/builds. Delivery remains uncommitted
on `main` based on `2488e71`. Production mounts, archive data, operation authority,
credentials, calendars, security, services and installed images were not touched.
Parallel tests/probe edits used isolated worktrees and were reviewed before copying
the exact owned files. The root checkout has one source writer.

Implemented `src/hfcache/read_database.py` as the controller-owned local SQLite
foundation, strict restart-only `ReadIndexConfig`, optional API lifespan ownership
and HFAPI023 failure classification. Dedicated writer and bounded SQL read snapshots
remain independent of the operation store/runner. Stable protected owner inode and
checksummed migrations bind controller/archive/application/schema identity. Archive
and operation-state overlap, unsupported mount types, modes, links, foreign-device
files and unexplained entries refuse. Existing state is not automatically replaced.
WAL pressure, separate startup/query deadlines, row/byte/queue ceilings and local
reader-age observations bound the SQLite lane. Initial generation0 fails explicitly
as initializing; HTTP v2 and data ingestion are still owned by their eligible later
packages. The legacy profile does not open SQLite. INV-024/ADR167 now link the actual
implementation and real-file evidence; configuration/jobs/archive algorithms remain
file-authoritative with no new runtime dependency.

Human dispositions: created `docs/database-operations.md` for setup, runtime
qualification, preservation and rollback; linked from docs index and operations.
Updated server settings, container proof reference, CLI taxonomy, INV-024 and
ADR167. Kept current host deployment templates in legacy mode and existing profiles,
history, provenance and licensing. No docs or compatibility behaviors removed.
The separate `read_index` table's defaults/bounds are checked against source; its
TOML example does not authorize rollout. Core SQLite semantics were reviewed against
[WAL](https://www.sqlite.org/wal.html), [network filesystems](https://www.sqlite.org/useovernet.html),
[PRAGMAs](https://www.sqlite.org/pragma.html) and the [backup API](https://www.sqlite.org/backup.html).

### Evidence and failed attempts

- `rtk uv run --locked --extra server --extra mcp pytest tests/unit/test_read_database.py
  tests/unit/test_read_database_api.py tests/unit/test_container_foundation.py
  tests/unit/test_docs_config_contract.py tests/unit/test_taxonomy.py -q`:
  **288 passed in5.93s**. Tests use actual disk SQLite (local XFS), concurrent
  snapshots/write transactions, real process exclusion and death, busy locking,
  SQLite_FULL, WAL pressure and clock budgets. Earlier real DB/API subset85pass
  in5.14s and initial integrated real DB suite68pass in2.42s.
- Isolated test harness attempts:25failed/38passed (wrong error attribute and
  unclosed fixture SQLite connections), then62passed/1failed (child Path import).
  Corrected old-source regression run65passed/3failed in2.17s reproduced reader
  COMMIT/ROLLBACK and unbounded writer result rows. Root source fixed all3. Early
  ASGI harness1passed/5failed used a single-use test operation store and seeded
  overlap cases before application startup; real factory negative cases plus fresh
  explicitly activated normal fixture fixed this. Next72passed/2failed exposed
  intentionally absent original-intent authority in unactivated normal fixture;
  seeded the existing test authority, leaving application behavior unchanged.
- Read-only audit evidence `.scratch/dbr-002/review-ownership-and-transactions/`,
  `review-deadlines/`, `review-future-wal/` and `review-future-wal-nockpt/`
  reproduced replaceable owner lock, embedded write COMMIT, deadline misses and
  unknown-future WAL checkpoint-on-close. Bound owner inode, denied per-unit
  transaction/connection control, enforced deadlines, disabled implicit close
  checkpoints and validated unknown clean databases in immutable RO mode only
  under ownership with no WAL. Initial fix yielded69passed/5failed because empty
  sidecars appeared on clean refused databases; read-only prevalidation fixed it.
  Crash-retained future WAL regression preserves exact main/WAL bytes/inodes and
  names; SQLite transient SHM read marks may change. Tests also verify replacement
  refusal, short-statement deadlines, cancelled startup joins and cleanup.
- Owned UBI application image runtime **passed**. Exact commands, hashes and failed
  setup attempts in `.scratch/dbr-002/container-runtime/accepted-runtime.json` and
  linked artifacts. Image `sha256:ca1fb242d0f8edd5eae4f761f18adaba46ce04893e3f8a2174a64bf681b5c7c8`,
  pinned base ancestry,204596177bytes; build65.308s, probe4.883s; proof SHA256
  `8d3d221632712a54a1410ba1ca1fa6aa7be00a536add1e88c2a78c4b7c53cad5`.
  Actual linked SQLite3.53.1, source ID
  `2026-05-05 10:34:17 c88b22011a54b4f6fbd149e9f8e4de77658ce58143a1af0e3785e4e6475127e9`,
  threadsafety3, WAL/FK1/FULL2/busy250/autocheckpoint0/trusted0,0700 parent and0600
  DB/sidecars, committed row visible through true read-only connection, PASSIVE
  checkpoint `[0,3,3]`. Verified isolated graph/run/tmp/OCI roots and exact stopped
  owned container. This used the DBR-001 wheel to qualify the selected portable
  Python/UBI runtime, not the new index code, release, installed or production
  acceptance. No host binds, probe networking or production state. Wrong system
  Python first probe measured3.46.1 (wrong interpreter) and a script import failed
  3.14 syntax; canonical uv-linked runtime3.53.1 passed. Failed preparatory owned
  container harness path indexing retained; corrected before image operations.
- Foundation probe focused119passed (isolated,0.66s); real SQLite payload covers
  actual local runtime, separate from actual image proof. Full-project Pyrefly
  **0 errors** (30 suppressed,71 warnings not shown); initial test Optional-path
  narrowing caused15 errors, fixed with known fixture paths. Final Ruff check and
  format pass (1010 files), `git diff --check` passes. Initial focused lint issues
  (imports/line lengths/magic/positional-only settings) fixed.
- Initial Python exporter refused changed audited server config as intended. Reviewed
  only private server settings, lifespan ownership and HFAPI023 safety classification.
  Browser bindings now accept HFAPI023/exit20 and reject contradictory exit10. Export
  and generate via official scripts; definitions, route rows and operation results
  unchanged, only source digest and audited bootstrap/problem context hashes changed.
  `rtk pnpm --dir web run check:wire`:179 matching definitions. `rtk pnpm --dir web
  exec vitest run test/api-client.unit.test.ts`:72 passed in1.23s.
- Owned process functional witness **passed**: `rtk uv run --locked --extra
  server --extra mcp python .scratch/dbr-002/lifespan-fixture/verify.py`. Three
  real Uvicorn children bound ephemeral loopback sockets: legacy once, indexed
  twice against the same local DB. Six authenticated version/capability replies
  were200. Legacy opened no index; both indexed starts classified generation0 as
  initializing and retained controller UUID across process restart. Audit/OS-path
  guards and outbound-connect denial recorded0 archive/0 outbound attempts.
  All children exited0 with writer lanes drained, no operations or archive created.
  Exact commands, responses and closure under `lifespan-fixture/run1/`; summary
  SHA256 `9d2996bfa70e3993047d1be2e988a162c9f4204384e3fed10a45ba550b6238bd`. This is source-process
  validation, not indexed HTTP routes or installed acceptance.
- Required strict package gate **passed**: `rtk proxy bash -c 'scripts/check.sh
  --require-web --with-build > .scratch/dbr-002/package-gate.log 2>&1'`. Candidate
  source/test/doc hashes in `.scratch/dbr-002/package-inputs.json` (24 files,
  SHA256 `16991073b9bf127d89fb7e33aa16190864a2aaff2f88a8b73cd1ceb6bc723fb2`).
  Python gate10158passed/52deselected in1177.79s, build and three wheel
  installation profiles passed. The terminal command returned0. The full web/build
  evidence is summarized below. This package gate does not replace the final
  integrated stage gate on its final source.

Next: DBR-003 is eligible. Its projection schema must retain local SQLite ownership,
checksummed forward migration and fail-closed generation semantics. In particular,
choose memory or verified local temporary SQL storage before exposing normalized
queries that might spill intermediate work. The current fixture does not prove
future catalog/transport query paths. Later stages remain draft.

## Completion evidence

Completed 2026-11-10 on explicitly uncommitted `main` based on `2488e71`.
All24 package input hashes matched after the terminal strict gate; manifest SHA256
`16991073b9bf127d89fb7e33aa16190864a2aaff2f88a8b73cd1ceb6bc723fb2`.
Log SHA256 `b8fb7192e16d2e008d9709ad53767c08a8f0103625a4e7f2741dea755bb004bd`.

- Full `scripts/check.sh --require-web --with-build` returned0. **10158 passed**,
  52 deselected in1177.79s, source/wheel build and all three locked wheel profiles.
- Strict wire export/check, lint/types, negative fixtures, auth sandbox and
  functional-metadata checks pass. Web unit **3811/45 files**, combined
  **4171/72 files**, coverage statements93.27%, branches89.83%, lines94.89%.
- Built UI manifest `bbb3aeb132c65262f9c7aea87f3e56db047daf30d24e3b1d539bd3e3f4196b6d`,
  built Chromium **16/16 in45.6s**, actual200%/320CSS zoom pass with owned PID
  closure. Real HTTP/API React fixture passed, evidence `.scratch/web-read-fixture-00ur46vx`.
- Isolated wheel/install compatibility smoke **16 passed** in43.69s,10194 deselected.
  Actual source-process SQLite and built-runtime proof scopes are retained above.

No installed/production acceptance or final stage acceptance is claimed. Ingestion,
indexed query/transport/Library integration and full workload/outage evidence remain
required in their own task records. No release, deployment, storage/security change
or calendar enablement occurred; those remain separately authorized actions.
