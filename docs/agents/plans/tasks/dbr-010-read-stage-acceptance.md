# DBR-010: Close stage 1 with compatibility and documentation acceptance

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 1: Database-backed reads](../2026-11-10-plan-database-backed-reads.md) |
| Depends on | [DBR-009](dbr-009-read-resilience-performance.md) |
| Owner | Codex, authorized stage-1 execution |

## Outcome

Deliver a reviewable, fully tested indexed-read implementation and a safe operator handoff without activating later stages.

## Required context

All DBR tasks; stage acceptance/rollback; `docs/agents/workflow.md`, release policy; documentation-maintenance; source and integration evidence.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Re-run integrated parity, compatibility, auth, outage and benchmark checks against the final relevant tree; reconcile any baseline drift.
2. Run the full strict web/build gate and verify base/server/MCP packaging without inventing installed-host evidence.
3. Rehearse explicit legacy-to-indexed enablement and reverse read-profile selection on an owned fixture; confirm no archive or command authority changes.
4. Review human navigation from README/docs index through common browsing and exceptional recovery. Consolidate obsolete duplicate read advice only after repairing links/examples and preserving supported legacy instructions.
5. Record exact acceptance, remaining site-specific rollout prerequisites and any failure limitations in the task/progress handoff. Mark stage complete only when required source/owned checks pass; clear selector and leave stage 2 draft.

## Acceptance criteria

- All stage-1 acceptance items have actual evidence and no knowingly stale human instructions remain.
- Required source and owned functional checks pass on the final tree; unperformed deployment checks are explicitly separate.
- Existing planning history and unrelated work remain intact.
- No push, production conversion, schedule activation, archive initialization or stage-2 work occurs.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Complete the human-document disposition inventory, tested examples, links and progressive-disclosure walkthrough. Update only concise agent routing needed for the new implemented area; retain all planning/history records.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

The procedures below remain required until their recorded checks pass. Add cases to
the appropriate suites and record their real file paths and exact commands.
Use real SQLite/process/storage boundaries where the procedure requires them; mocks
do not prove those properties. Full details are in the
[testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Required procedure | Result | Evidence |
| --- | --- | --- | --- |
| Unit | Review all new unit coverage and strict contract negatives; rerun focused regressions affected by final documentation/contract edits. | passed |137 integrated,55 final copy/profile/body/API and933 final22-file regressions pass. Complete suite remains under the repository-gate row. |
| Integration | Run final import/rebuild/profile-rollback and cross-transport parity integration suites. | passed | Actual same-authority profile rehearsal12 cases and933 final current-primary import/rebuild/parity/transport regressions pass. Both final namespace profiles pass18 REST/4 CLI/14 MCP. |
| Functional | Run `scripts/check.sh --require-web --with-build` plus the required owned real-API/Caddy and benchmark acceptance not already in that gate. | passed | Full5 final-cohort10k/20-reader benchmark, final namespace/60-second reconciliation, fresh large built-UI attempt2 root/prefix and final strict web/build gate pass. All failed attempts remain. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed |27-file human disposition/journey audit and final219-document/32-helper alignment pass, including final cold-recovery recipe. Final source gate still checks the complete package. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | Final strict attempt1 exited0 on2026-11-11.11232 Python/52 opt-in deselected; all web/build/wheel checks pass. All990 frozen inputs rehash without changed/added paths. Exact results and hashes below. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated2026-11-11 after DBR-009 strict attempt2 exited0 and all989 frozen inputs
rehash with no changes/additions. Existing branch remains main at2488e71, with the
coherent uncommitted stage implementation and supplied planning bundle preserved.
Full3 measured benchmark, final928 regressions, large built-UI6, real60-second/mount
isolation and failure/backup evidence are accepted source-package inputs. Cold
budget refusals and all failed attempts remain explicit in DBR-009. Later stages
remain draft. No rollout/publication/production/calendar authority is introduced.

Next review final navigation/contracts and delivery policy, rehearse reversible
legacy→indexed→legacy selection on an owned fixture with unchanged archive/config/
operation authority, re-run final integrated/parity/auth/benchmark validation and
the strict web/build gate, and reconcile the final source handoff. Root owns this
canonical record and delivery. Independent owned checks and read-only reviews
will use explicit file ownership and source identities.

Current workflow/release and documentation-maintenance policies were reviewed.
Delivery is a coherent local commit after validation. Release version changes,
publication, images/tags, deployment, calendars and live-host actions require their
own scope. Existing planning/history and original bundle drafts remain intact.
INV024/ADR167 remain the affected invariant/decision; final routing and acceptance
add no new architectural identity. `AGENTS.md` gains one concise indexed-read
router row pointing to current human contracts/runbooks, with its existing content
retained. No human page or history is retired by this audit.

Independent work owns a repeated owned profile-selection regression, read-only
human-journey/disposition review and a fresh final benchmark. Full4 uses the exact
accepted production modules and benchmark protocol, a fresh10k/1009834-file corpus,
20readers/1000samples/20warmups/4CPU8GiB and existing defaults/targets. Its unit is
`hfcache-dbr010-final-benchmark-20261111-a`, exec session18007, evidence under
`.scratch/dbr-009/benchmark-worktree/.scratch/full-controlled-4`. Other work remains
light/static while measurement runs. Profile regression will use an isolated copy
of current source and owned archive/config/JSON operation state only.

### Profile rehearsal and repeated performance checkpoint

Human journey review found a complete README/docs-index path to Library/details,
client setup, local index preservation/backup, read-profile rollback and exceptional
recovery. It records27 changed human Markdown files (3create,24update,0retire),
seven retained common owners and the separate AGENTS routing change. Exact paths,
reasons and hashes are in`.scratch/dbr-010/human-documentation-audit.json`, SHA256
375f3baff653a254cd20a93e5d9d8aed596f3201f3948e5906bfed8cf893f0f3.
The prior strict gate validates219 human documents/32 helpers. Final CHANGELOG,
router and subsequent ADR clarification still require the final gate.

The new owned profile regression runs legacy→indexed→legacy→indexed at both root
and`/management` on the same loopback authority/archive/config/JSON operation state.
It exercises all14 SDK MCP tools with schema1→2→1→2, actual REST/ApiClient strict
profiles, exact manifest/digest identity, no indexed source access, owner drain,
retained controller/generation and unchanged archive/config/operation snapshots.
Its final isolated new+database-API/bootstrap selection passed12 in24.18s. Log
`.scratch/dbr-010/profile-transition-tests-2.log` SHA256
f7606feb91d16d2cd0ec035ad61fdbc6af1b6391b5b4daac52f60ef9d3d452cf.
The first two profile cases passed22.61s. Static fixture/type findings were repaired
before that final selection, with no runtime test failure. This proves current
binary read-profile control, with installed/older-binary acceptance separate.
The frozen new test383bb47d75dac706fd77c15b6f8f4ad7f844d4db2331c8a8aa27b0fe74131248
is copied to primary and is being rerun with the final relevant source.

The required full4 repeat used the same production cohort and controls. It ran all
16000 measured/320 warmup requests without errors and passed counts/concurrency/
source/resource/cold reporting and every other latency/outage criterion, but
exited1. File p95 was100.443955ms baseline and102.796207ms source blocked against
100ms. Other baseline p95 was123.594/151.323/85.328ms, blocked122.757/144.934/85.585ms.
The failed required check is retained at
`.scratch/dbr-009/benchmark-worktree/.scratch/full-controlled-4/results.json`,
SHA256478ba947661f137496acd6f0dfa3ebf31a373d82e3ba7a95bfe9be08065403b4.
All81 import units had zero errors, maximum WAL28106672bytes, peak memory1094230016
bytes, no OOM/throttling, exact source hashes and full process/unit drain. Cold
startup18281.578ms and bounded cold/query-warmed refusals1002.856/1002.906ms remain
explicit. Stage acceptance waits for a passing final repeat.

The remaining copy cost has a narrow correction under the already-validated closed
cache-payload premise. Its fresh worker-owned Envelope.data tree is reused after
metadata-only Pydantic serialization through two shallow model copies, keeping
field order. Cache misses retain full serialization. Both DTO and tree stay private
until byte sealing, with all raw-registry, predicate, size and MCP guards in place.
ADR167 records the lifetime. Independent design review found no blocker; actual
four-workload micro comparisons preserve complete values, recursive order and exact
bytes. File dump76.401→27.861µs and dump+encoding167.633→118.674µs are component
diagnostics only. No serialized-response cache or new proof/configuration is added.

Primary API source is526fe97688a268416ebec5f9548bbbd6a67690016257930daff3130e2ea6de11.
Existing137 body/API/cache/query/MCP/privacy cases passed28.43s, including the
300-example/556-original typed-copy byte equivalence. An additional actual API
serializer spy and copied profile regression are running before the next benchmark.

### Human-document disposition inventory

The common journey is README→docs index→Library/details/client setup, with exact
contracts and DB preservation/backup/rollback/recovery linked progressively.
Final contract clarifications remain within INV024 and ADR167. No human page,
agent record, technical identity, licensing or provenance is retired.

| Human surface | Disposition | Preserved or added requirement |
| --- | --- | --- |
| `docs/README.md` | update | Role-based local-index operations and measurement navigation. |
| `docs/adr/README.md` | update | Decision167 and its archive-authority relationships. |
| `docs/adr/ad-12.md` | update | Local derived SQL observations alongside filesystem archive authority. |
| `docs/adr/decision-157.md` | update | Fresh-byte legacy parser guarantees and separate indexed imports. |
| `docs/adr/fw-01.md` | update | Standard-library SQLite derived state and file/operation authority. |
| `docs/api-client.md` | update | Explicit read profiles, schema2 scope and bounded aggregation. |
| `docs/api.md` | update | Versioned reads, observations, negotiation, bounds and refusals. |
| `docs/architecture.md` | update | Local projection with original archive and operation ownership. |
| `docs/cli.md` | update | Explicit indexed selection and observation-preserving output. |
| `docs/configuration.md` | update | Legacy/command policy snapshots and imported indexed policy identity. |
| `docs/containers.md` | update | Actual SQLite/runtime/transaction proof and persistent storage scope. |
| `docs/development.md` | update | Browser/isolation/performance fixtures, prerequisites and focused checks. |
| `docs/discovery.md` | update | Indexed freshness/coverage/query rules and scoped legacy browsing. |
| `docs/invariants.md` | update | Indexed observation invariant, read leases and exact publication bounds. |
| `docs/mcp.md` | update | Fourteen tools, strict profiles and profile-specific resource costs. |
| `docs/operations.md` | update | Read-index runbook navigation and original command authority. |
| `docs/schemas.md` | update | Derived evidence identity and explicit UI read-profile descriptor. |
| `docs/scripts.md` | update | Helper recipes, prerequisites and bounded effects. |
| `docs/security.md` | update | Observed SQL card retention and current authorization semantics. |
| `docs/server.md` | update | Local index settings, writer/read leases and background reconciliation. |
| `docs/web-ui/library.md` | update | Common indexed browsing/freshness/pages and retained legacy reference. |
| `docs/web-ui/repository-details.md` | update | Exact publications, bounded tabs/files and provenance. |
| `docs/web-ui/troubleshooting.md` | update | Initial/stale/incomplete/over-budget visible states and recovery. |
| `docs/adr/decision-167.md` | create | Accepted read projection, ownership, reuse and privacy rationale. |
| `docs/database-operations.md` | create | Canonical setup, diagnosis, preservation, backup/reopen and rollback. |
| `docs/read-index-performance.md` | create | Reproducible owned measurement and warm/cold interpretation. |
| `CHANGELOG.md` | update | Unreleased indexed-read behavior and compatible profile/artifact guidance. |

README, quickstart, archive recovery, consumers, web entrypoint, web migration/
rollback and CentOS deployment guides retain their existing valid responsibilities.
The final audit reviewed these seven owners explicitly. AGENTS receives one router
row separately from human guides. The prior full gate verifies219 documents and
32 helper descriptions, with both new helper recipes executed on owned fixtures.
The final gate will cover CHANGELOG/router, the new profile regression and the
copy-elision clarification. Archive/configuration/operation durable formats retain
their existing authority. Matching legacy profile rollback is an actual owned
rehearsal. Older-binary and installed-host rollout use preserved compatible
configuration/artifacts and their separately authorized deployment procedures.

Retain one scope flaw from DBR-004 in the final handoff. Its first supplemental
startup attempted read-only validation of`/run/hfcache/hfcache.lock.intent`, with
the open outcome unknown. That attempt was excluded. The accepted retry redirected
and verified all locks, configuration, state, socket and archive paths inside its
owned fixture. No archive job/mutation/live archive read was invoked by that
excluded startup. The exact failure and accepted evidence remain in DBR-004.

### Final-cohort repeated benchmark

Primary final copy/body/API/profile/bootstrap selection passed55 in45.90s, with
format/lint clean and Pyrefly0errors/two existing warnings. The actual API spy
confirms cached data bypasses the duplicate serializer traversal, while complete
response values and field order persist. All raw/final byte guards remain tested.

Fresh full5 passed, exit0, with full-scale/measured checks true. Its actual source
API526fe976/audit4529fdec and all other frozen modules match primary. Exact artifact
`.scratch/dbr-009/benchmark-worktree/.scratch/full-controlled-5/results.json`,
SHA256e28b1bbc38b96e90d77c729a7097bab2e077cc15a890932bb132861cac91cbfc.
The failed full4 SHA remains478ba947661f137496acd6f0dfa3ebf31a373d82e3ba7a95bfe9be08065403b4.
All16000 measured and320 warmup attempts succeeded with20 observed concurrent
readers,1000 per class/boundary/phase, production4worker/8SQL-reader defaults,
4CPU/8GiB and original1000ms query/64MiB WAL limits. Counts remain10000 repositories,
29700 retained plus1repair predecessor,29701 variants and1009834 files, with every
declared category validated. Fresh seeding took170.662s.

| HTTP server workload | Baseline p95 ms | Source-blocked p95 ms |
| --- | ---: | ---: |
| Library with facets |111.952477 |111.426721 |
| Technical Library with facets |129.726800 |132.932530 |
| Exact detail |85.538191 |85.398123 |
| File page |99.905783 |95.034528 |

Every target and outage-ratio check passed, maximum ratio1.0247114. The baseline
file-page margin is narrow and is recorded exactly. Source/Hub attempts and
importer errors were zero. There were78 bounded import units, maximum WAL26368032
bytes, largest class writer p95332.261ms and peak cgroup memory1102061568bytes,
with no OOM/throttling. Observations remained stale/incomplete in both phases;
fixture target health transitioned available→unavailable through the actual held
source timeout, source calls0→1. Both owned kernel-residency phases verified zero
pages. Cold startup17619.001ms, first kernel-cold Library refusal1001.684ms and
subsequent query-warmed technical refusal1002.389ms remain explicit diagnostics.
These results measure declared repeated-query behavior with admitted data reuse.

All126 parent and8×93 driver source hashes/relative paths match archive and primary,
all1000 ordinals/HTTP IDs and server timings correlate per class, all nine PIDs
exited, and the exact unit/cgroup drained. The launcher below ran from the benchmark
worktree and exec session35287 exited0.

```sh
rtk proxy systemd-run --user --scope --quiet --unit=hfcache-dbr010-final-benchmark-20261111-b --property=MemoryMax=8G --property=CPUQuota=400% rtk proxy env PYTHONPATH=/home/tyler/Projects/hfcache/.scratch/dbr-009/benchmark-worktree/src:/home/tyler/Projects/hfcache/.scratch/dbr-009/benchmark-worktree /home/tyler/Projects/hfcache/.venv/bin/python scripts/benchmark-indexed-reads.py --workspace .scratch/full-controlled-5 --repositories 10000 --files 34 --readers 20 --samples 1000 --warmup 20 > .scratch/full-controlled-5.log 2>&1
```

Final current-primary22-file focused regressions, actual namespace/60-second
reconciliation and production-built large-Caddy UI are now running in fresh owned
workspaces. Final documentation and full strict source gate follow those checks.
No further production code change is planned unless an actual check fails.

### Final focused and namespace checks

The current-primary22-file selection passed933 tests in173.25s, with source paths
and hashes checked before and after. Log`.scratch/dbr-010/final-focused-tests-1.log`
SHA2563e4f69998297390b607cc43f75bba2d32746061bd488153cb028aa7c4449d9a5
retains the results. The executed command follows. It covers query/cache/encoding/privacy,
real SQLite failure and connection ownership, actual REST/CLI/MCP and strict
profile compatibility. No final focused runtime attempt failed.

```sh
rtk proxy bash -o pipefail -c 'rtk env PYTHONPATH=/home/tyler/Projects/hfcache/src:/home/tyler/Projects/hfcache /home/tyler/Projects/hfcache/.venv/bin/python -m pytest tests/unit/test_read_database.py tests/unit/test_read_database_api.py tests/unit/test_read_database_pool.py tests/unit/test_read_projection_schema.py tests/unit/test_read_ingest.py tests/unit/test_read_ingest_guards.py tests/unit/test_read_reconcile.py tests/unit/test_read_resilience.py tests/unit/test_indexed_cache.py tests/unit/test_indexed_queries.py tests/unit/test_indexed_catalog.py tests/unit/test_indexed_body_encoding.py tests/unit/test_indexed_api.py tests/unit/test_indexed_mcp.py tests/unit/test_indexed_transport_visibility.py tests/unit/test_indexed_transport_acceptance.py tests/unit/test_indexed_profile_transition.py tests/unit/test_indexed_bootstrap.py tests/unit/test_redaction_fastpaths.py tests/unit/test_sanitized_json.py tests/unit/test_read_visibility.py tests/unit/test_json_encoding.py -q --basetemp=/home/tyler/Projects/hfcache/.scratch/dbr-010/final-focused-tests-1 2>&1 | rtk proxy tee /home/tyler/Projects/hfcache/.scratch/dbr-010/final-focused-tests-1.log'
```

Both final owned mount-namespace fixtures passed on their first attempts. Each
exercised18 REST reads,4 CLI commands and14 actual MCP tools while the archive
was an empty read-only mount and Hub/network access was denied. Request-source,
Hub and network attempt lists are empty. Original source bytes/inodes and parent
namespace are preserved, all owner threads and parent/child processes drained,
and150 primary source hashes match. Root missed-hint reconciliation used zero
hints, advanced generation1→2 and became visible in60.090155s within the configured
120-second interval-plus-budgets bound. Exact commands, per-artifact hashes and
closure facts are in`.scratch/dbr-010/namespace-final-handoff.json`, SHA256
501cf2bf40c028d47f32888018adb12249a89f0f16d211426d58d26c28a4422e.

### Final large-UI first attempt

The first final large-Caddy attempt exited1. The initial uncached Library returned
503/HFAPI005 within its existing SQL budget. The built UI visibly displayed
"Indexed data is unavailable" and its diagnostic, while its test at
`web/test/indexed-api/indexed-api.spec.ts:219` required immediate stale data.
This is an actual failed functional attempt, retained under
`.scratch/dbr-010/large-indexed-ui-attempt-1`, including browser log, screenshot,
error context, real request trace and result. The fixture proves source/owner/API/
Caddy drain and unchanged archive bytes. It did not reach the remaining browser
journey and contributes no passing large-UI acceptance. The refresh recovery
path and test expectation are under review before retrying. Production deadlines,
benchmark targets and the stale-data assertion remain unchanged.

The preserved first log SHA256 is
c5b63167c2f4fe5e2c4f4c584e7a7aa04b89d21dc316cd0136a0102859658d9d
and its result SHA256 is
43399ed0b5130077d4c267cb624f7c5651f408267ab1528edfa775708fcf3af6.
Review confirmed a cold-query deadline, with source already timed out before
browser launch. The large browser journey now handles only this classified
503/HFAPI005 by asserting the unavailable status, exact diagnostic, unloaded
matching count and absent model, then using genuine **Refresh library** with a
fixed three-attempt total. It records each status/code and still requires stale
success before the unchanged exact-publication, paging, one-request, auth,
accessibility and zoom assertions. The small initializing journey is unchanged.
This is an explicit user recovery workflow inside one test execution. Any third
refusal or another error still fails the test. No Playwright retry, deadline,
production code or benchmark target changes. `docs/development.md` documents the
procedure. Fresh attempt2 uses the same launcher with workspace/log suffix2.

One documentation check was invoked with system Python and failed before checks
because that interpreter lacks `markdown_it`. Its original traceback remains in
`.scratch/dbr-010/documentation-alignment-final.log`. The corrected invocation
uses the existing locked `.venv/bin/python` and retains a separate attempt2 log.

### Passing final large UI and frozen strict gate

Fresh large-UI attempt2 exited0. Both root and`/management` passed the complete
production-built real Caddy/TLS/Basic/API/SQLite browser journey in17.1/16.7s.
Each owned projection holds10000 repository records and1009834 file rows. Initial
Library returned200 on both runs, followed by the required stale/incomplete,
exact files/digest/paging, one-composed-request, auth retirement, keyboard/axe and
real200%/320CSS-pixel assertions. Thus the conditional initial503→Refresh branch
was not exercised in these passing runs. The earlier observed503 remains a failed
attempt with truthful visible refusal. Both runs have zero source denials, external
requests, page errors or axe violations, and exact source/API/Caddy/browser drain
with original archive bytes preserved. Private short runtime was removed. Result
`.scratch/dbr-010/large-indexed-ui-attempt-2/result.json` SHA256
5042c8532f91dc74c064d22021c93b79d4d50fa9f1a3007024343b8545cd7fc2
retains tool hashes, per-profile corpus/request/process/source evidence and build
identity. The actual launcher follows.

```sh
rtk proxy env PYTHONPATH=/home/tyler/Projects/hfcache/src:/home/tyler/Projects/hfcache .venv/bin/python scripts/check-web-indexed-fixture.py --caddy /home/tyler/Projects/hfcache/.scratch/web-005-offline-inputs-6q_nipjw/caddy --certutil /home/tyler/Projects/hfcache/.scratch/dbr-008/functional-nss-tools-1/usr/bin/certutil --browser-cache /home/tyler/Projects/hfcache/web/.cache/ms-playwright --runtime-parent /home/tyler/Projects/hfcache/.scratch/dbr-010 --large-catalog --workspace .scratch/dbr-010/large-indexed-ui-attempt-2 > .scratch/dbr-010/large-indexed-ui-attempt-2.log 2>&1
```

Final web lint/format and types exited0 after the spec correction. Locked
documentation alignment passed219 human documents/32 helpers, log SHA256
6fe5761029ca85259f6586ac067cf7e2f2987dcc7382c785014a0a0826f85f9b.
Independent final source review found no scope/compatibility blocker. It checked
the private cached-copy/byte/privacy fences, reader lease cleanup/poison ownership,
atomic promotion and one-slot/late-source behavior against the final cohort.

Strict attempt1 launched only after the large UI completed, with all990 non-agent
source inputs frozen in`.scratch/dbr-010/package-inputs.json`, SHA256
b1055b3c9f25d2089f360267ff4e63399122db9da2cd7305ce8ed99be4b3d352.
Canonical execution records remain mutable and are excluded from this source-input
manifest. Primary API526fe976 and all benchmark production modules remain frozen.
The exact launch command follows. Exec session7322 and log below are still pending.

```sh
rtk proxy env HFCACHE_WEB_INDEXED_CADDY=/home/tyler/Projects/hfcache/.scratch/web-005-offline-inputs-6q_nipjw/caddy HFCACHE_WEB_INDEXED_CERTUTIL=/home/tyler/Projects/hfcache/.scratch/dbr-008/functional-nss-tools-1/usr/bin/certutil HFCACHE_WEB_INDEXED_RUNTIME_PARENT=/home/tyler/Projects/hfcache/.scratch/dbr-010 PLAYWRIGHT_BROWSERS_PATH=/home/tyler/Projects/hfcache/web/.cache/ms-playwright scripts/check.sh --require-web --with-build > .scratch/dbr-010/package-gate-attempt-1.log 2>&1
```

### Preserved bundle and separately authorized rollout

Independent delivery review checked the original distribution `SHA256SUMS`.
All58 inventoried paths exist. Forty-six remain byte-identical, including all38
later-stage plan/task files and eight other support/provenance files. The12
implementation changes are the stage1 plan, its ten task records and the bundle
README's authorization/routing clarification. The original distribution manifest
remains unchanged, SHA256
cdbb988cdcf6c1198a57986d536aa1bc2137cdd80c14f8e2dd3dab40dd4496bc.
It remains provenance for the supplied drafts. Later-stage plans remain draft
and their tasks remain pending. The original bundle will accompany the coherent
local source commit to preserve its complete linked history and navigation.

The following installed actions remain outside this source implementation's
authorization. They require explicit rollout scope and the named prerequisites.
They contribute no installed or production acceptance to this task.

| Rollout action | Concrete prerequisite and evidence still needed |
| --- | --- |
| Build/select a release | Reviewed clean committed source, matching immutable backend/UI artifacts and existing native/rootless release procedures. No version, tag, push or image publication is authorized here. |
| Provision/select an installed index | Approved persistent local filesystem, service ownership, linked SQLite>=3.51.3 proof in the exact installed runtime, retained predecessor/state and authorized drained read-profile selection. Existing archive/operation/configuration authority and lock inode remain intact. |
| Import the real archive | Authorized installed service and available configured mount, exact archive UUID, bounded import/reconciliation, visible coverage/freshness and preserved refused evidence. No production import or archive initialization was performed for this stage. |
| Installed browser/API/MCP and rollback acceptance | Authorized native/rootless host, matching artifacts, actual TLS/Basic/reader identities, original host safety prerequisites and applicable browser engines. Current-source profile switching and owned Caddy/Chromium fixtures do not supply that evidence. |
| Site-specific performance and resilience | Approved real catalog/storage and resource envelope, measured cold/warm/hit/miss/Basic-auth behavior and NFS outage/drain procedure. The owned bearer/virtual-disk benchmark does not establish physical SSD, production or Basic-auth latency. |
| Production jobs, calendars or later stages | Separate explicit authorization and their own plans/acceptance. Existing production holds and original operation handles retain their recorded status. |

## Completion evidence

Completed2026-11-11 as source/owned stage acceptance in this coherent local commit,
based on main2488e71. DBR001–009 dependencies are completed. The final required
strict command above exited0 on its first DBR010 attempt. Log
`.scratch/dbr-010/package-gate-attempt-1.log` SHA256
545d50d54025662d49d88b4e117eb2979e7578749eb50c1d676d05c9daf10033.
The before/after manifest remains
b1055b3c9f25d2089f360267ff4e63399122db9da2cd7305ce8ed99be4b3d352,
with990 files and empty changed/added lists after the gate. The reviewed delivery
set has236 paths, entirely within these frozen source inputs, the supplied59-file
planning/provenance bundle and existing selector/progress records. Ignored private
runtime/fixture artifacts and local environment are excluded from delivery.

Final strict results are exact.

- Lock check/sync, Python format/lint, Pyrefly0errors, authoritative contract
  export and219-human-document/32-helper alignment pass. Pyrefly retains30
  suppressions and75 existing warnings.
- Python11232 passed,52 opt-in deselected in1338.09s. The excluded live/NFS cases
  are separately scoped and contribute no production acceptance.
- Source distribution and wheel build pass. Locked base, server and server+MCP
  wheel installation/import/help/version profiles all pass.
-209 generated transport definitions, web lint/types, negative strict fixtures,
  23 sandbox metadata and19 functional-driver metadata tests pass.
- Web utility4033 tests/49 files and combined4404 tests/79 files pass without
  skips. Coverage is92.47% statements,88.98% branches,93.71% functions,94.07% lines.
-16 built Chromium tests pass45.8s. Actual browser200%/320CSS-pixel Library
  control/keyboard/scroll/paging checks pass with owned browser/listener closure.
- Real HTTP/API React read fixture passes at
  `.scratch/web-read-fixture-41c8ewd0`. Production-built indexed Caddy/TLS/Basic/
  SQLite root and`/management` workflows pass at
  `.scratch/web-read-fixture-k4iwb58w`, with empty source-denial lists and exact
  source/API/Caddy/browser closure. Their ordinary initial503 is the expected
  not-yet-selected index state, followed by explicit ready/refresh success.
-16 actual wheel smoke/installed-socket compatibility tests pass42.98s, with
  11268 other tests deselected for that marker selection.

The final primary production cohort is unchanged from full5. API
526fe97688a268416ebec5f9548bbbd6a67690016257930daff3130e2ea6de11,
read database a9aa97b429248fd50c4dd9a436cd112010054bc009aa559b47d7a575dbda6d64,
indexed queries5c705538f0448a18f0812b6dc79f9cefbcb4f406136bc4fcc13b3a864325f671,
indexed cache bfd5bca11d9d89452a041a8c97e39eeddad82a9f0dc4d2908cf6047334bd92bf,
wire audit4529fdeccb29ff7b08adf965c975700414dbcf43e033305dfd106485783d0d5d.
The manifest binds all remaining production, test, generated and human-guide
inputs. Final focused/profile/namespace/large-browser and full5 benchmark exact
commands/results above qualify their corresponding source boundaries.

Stage1 delivers one protected local SQLite writer and bounded target-aware
projection lifecycle, validated isolated ingestion/reconciliation, coherent
indexed queries and exact publication pages. Library/details, versioned REST,
explicit reader CLI/client and the same14 read-only MCP tools consume its
strict observations. Current auth/redaction and archive/consumer guarantees
remain effective. Stale/incomplete/initial/unavailable states retain truthful
coverage and provenance. Legacy remains the default, with an actual owned
legacy→indexed→legacy→indexed rehearsal preserving original file/operation
authority. ADR167/INV024 and27 human-document dispositions are reconciled.

Owned full5 warm repeated-query performance passes all declared targets with
16000 measured reads and zero errors under20 readers/4CPU8GiB. Its narrow
99.905783ms baseline file p95, warm data reuse, REST bearer class, virtual local
disk/unknown physical backing and bounded first-cold/query-warmed HFAPI005 refusals
remain limitations. Failed full4/earlier measurements and the first final large-UI
failure remain intact. The new conditional cold-refusal Refresh branch was not
exercised by the two passing large-UI runs, both of which returned200 initially.
The excluded DBR004 startup's read-only default intent-lock validation attempt
and unknown open outcome remain disclosed above and in its original task.

No required source check remains pending. The separately authorized installed/
production actions and their concrete prerequisites remain in the table above.
No installed/production performance is claimed. Stage1 is accepted, the active
selector is cleared and later stages remain draft. Existing histories, original
bundle checksums, licensing/provenance and all earlier environmental/production
holds remain preserved. Delivery stops at the local commit.

Post-completion record checks pass. Markdown parsing resolves42 local links in
the selector, stage1 plan, final task and bundle router across four documents,
with zero missing targets (`.scratch/dbr-010/final-agent-links.json`). The locked
`scripts/check-docs.py` repeat again passes219 human documents/32 helpers at
`.scratch/dbr-010/final-record-alignment.log`. `git diff --check` is clean. A final
original-bundle rehash again finds all58 original paths present and all38 later-
stage files byte-identical. No production input changed after the strict gate.
