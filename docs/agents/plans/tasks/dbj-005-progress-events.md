# DBJ-005: Persist progress and resumable observation

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-004](dbj-004-worker-protocol.md) |
| Owner | Codex, authorized stage-2 execution |

## Outcome

Expose useful real progress and reliable reconnects without making event streams authoritative job outcomes.

## Required context

DBJ-004; command progress/reporting hooks; current browser observer/state code; Caddy proxy routes; job/read contracts.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Capture supported phase, transferred/verified bytes, known totals, item progress and worker heartbeat; represent unknown totals explicitly and distinguish transfer from verification work.
2. Coalesce high-frequency measurements under a documented bounded budget while persisting phase/terminal transitions immediately; preserve exact byte integers and monotonic per-attempt counters.
3. Add sequenced REST server-sent events with durable event IDs, bounded retention, explicit gap/resnapshot behavior, authentication and polling fallback.
4. Never hold a SQL transaction for an open stream. Bound connections and protect the write queue from slow readers; document Caddy streaming configuration only where needed.
5. Reconnect by fetching authoritative job state plus missed events. Final status comes from the committed result, not an elapsed-time percentage or a progress message.
6. Keep event observation outside MCP; its fourteen metadata tools remain read-only and do not gain job-control capabilities.

## Acceptance criteria

- Progress reflects actual supported measurements and never invents completion percentages.
- Reload/reconnect can resume observation or resnapshot after an event gap without resubmission.
- Slow/disconnected clients cannot block job commits or retain DB transactions indefinitely.
- Polling and event paths converge on the same authoritative job state.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update Jobs/API/client/proxy guidance with progress meanings, reconnect and streaming limits. Keep event IDs and attempt diagnostics in the advanced reference.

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
| Unit | Test counters, unknown totals, event ordering/gaps, coalescing and overflow/precision handling. | passed | Strict gate4 passes 12,666 backend tests, 4,426 web unit and 4,797 combined cases. Includes exact u64, 43 browser observer and 14 real-process/closure regressions; no selected case skipped. Detailed focused commands and failures remain below. |
| Integration | Run concurrent real progress writes and bounded event/poll readers; interrupt the connection and expire event prefixes. | passed | Real SQLite/process/TCP/ASGI, concurrent retention/reader, worker report and actual schema7 predecessor-refusal checks pass. Gate4 repeats the complete owned root/prefix API and Caddy fixtures; all 1,087 inputs verify unchanged. |
| Functional | Follow a job through Caddy from a fresh browser/CLI session and verify phase progress, gap recovery and no automatic repeated POST. | passed | Gate4 durable result3275342b…afca3bde passes root/prefix production observers, newly committed-frame EOF, gap/epoch resnapshot, fresh context/CLI, one POST, original-result agreement and graceful shutdown. Source fixtures only; no installed/production acceptance. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed | Strict checker passes 221 human documents/33 helpers; focused safe-help/docs/helper controls pass 212 tests. Independent human/native/inventory reviews and all failed attempts are preserved. Human dispositions below are complete; no legacy recovery history removed. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | Attempt4 exits0, all checks passed. Gate log SHA256 b22b688461cca0227074a02555f83c84922c2044ae88ae641f9987a5f81d3c6e; all 1,087 inputs unchanged against manifest ef53d38b9d91c966db7a77879d9d5179c79e723b6b3411575edcd7cee9cb2b76. Three failed gates remain preserved. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated on clean main82d237b after DBJ004 completed strict gate3 and local commit.
Only DBJ005 is loaded; task6+ remains unread and stages3–5 draft. Current selector
already points here. Root is sole primary writer. Three independent read-only
inventories inspect actual domain measurement hooks, native SQL progress/event/
retention seams, and authenticated SSE/client/browser/Caddy boundaries. Root
reviews affected INV025/024 and ADR168 plus relevant existing streaming decisions,
then updates contracts before assigning isolated source ownership. Ephemeral
coordination stays outside versioned docs; canonical status/evidence remains here.

Scope: persist actual supported phase and measured transfer/verification counters,
explicit unknown totals and worker heartbeat; bounded coalescing without delaying
phase/terminal facts; authenticated sequenced REST SSE with finite retention,
explicit gap/resnapshot and polling fallback. Never keep SQL open for a stream,
let slow readers block commits, derive outcome from progress, replay a POST on
reconnect, or widen the fourteen-tool read-only MCP surface. Normal product UI
replacement remains later work; owned task5 functional observation is required.
Source/owned fixtures only; deployment/publication, production data, live schedules,
existing-archive init and host/NAS/mount/security changes remain unauthorized.

Preserve first7migration checksums and old canonical intent bytes. Review exact
integer precision beyond JavaScript safe-number limits rather than silently
rounding measured bytes. Existing history expiration validates only a100-event
page: fix any complete-validation/retention issue deliberately before longer
progress histories. Keep compact job/result/binding authority independent of
verbose-prefix retention. Every uncertain attempt retains the active slot;
recovery/retry implementation is not implicitly part of progress observation.

DBJ004 retained actually tested schema7wheel:
`.scratch/dbj-004/schema7-wheel-from-gate3/hfcache-0.3.4-py3-none-any.whl`
SHA256e58dcdc7a591d52fc093de93359f5d9f573f9e05fc9750ea9ffd2ecf16c8b39e.
All169Python modules match accepted82d237b bytes; separate accepted-commit proof
`.scratch/dbj-004/schema7-wheel-from-gate3/accepted-commit.json`
SHA25619315d383834a189eb498e6070816fa1eb6c3ad8fca70f5e61c071d4aafcf5d1.
Preserve its original provenance and every prior failed/interrupted task4 record.
Next concrete action: finish inventories and relevant contracts, freeze exact
counter/event/resnapshot DTOs, SQL retention guarantees and stream lifecycle/
authorization/connection budgets, then implement and validate isolated packages.

The inventories and contract review are complete. Reviewed INV025/024 and
decision168; amended Jobs/API/server/CLI contracts before implementation. The
telemetry contract uses canonical unsigned64 decimal strings, separate measured
SDK transfer and content-read counters, explicit unknown totals and at most200
ordered item/metric scopes. Existing estimated `downloaded_bytes`, immutable
intent/policy bytes and outcome authority retain their meanings. Public bounded
snapshots and finite event streams release short metadata leases before awaiting
the reader. Durable cursor scope includes job/execution/sequence; prefix loss and
execution changes explicitly require resnapshot. MCP remains fourteen read-only
metadata tools. Startup authentication and current privacy checks apply to each
new observation request/frame respectively.

Implementation ownership uses three isolated worktrees from82d237b: typed domain
measurement/worker hooks, append-only SQLite migration/observation/result reads,
and HTTP/Python/browser/Caddy observation. Root owns shared DTO/protocol/wire
contracts, integration, CLI, human documentation and the final gate. Support-only
copies are excluded from delivery patches. Root remains sole primary writer.

Initial shared-model validation: `.scratch/dbj-005/model-tests-attempt-1.log`
recorded48pass/1fail (timestamp serialization fixture compared normalized
timestamp spelling); fixed the assertion to compare the intended typed progress
payload, preserving source behavior. Attempts2/3 each pass49tests (1.92s/1.00s).
Initial lint rejected a fullwidth-digit literal and unqualified `pytest.raises`;
the negative fixture now spells `\uff11` and retains an explicit failure match.
No required test was removed or skipped.

Reviewed only six new telemetry/model hooks plus the changed JobEvent kind
binding; verified the existing JobSubmission canonical hook pin is unchanged.
Export attempts1–3 refused stale source pins/an unsupported Pydantic chained
representation; placing the field constraint before the existing before-validator
uses the already supported closed string representation without adding a generic
schema escape. Attempt4 wrote the reviewed IR. Browser generation attempt1 refused
the new decimal pattern until its ASCII grammar and true end-of-input behavior
were explicitly audited. Attempt2 succeeds with258 precise transport types.
The Python registry now applies the existing strict JSON enum boundary to the new
observation DTO module too. Exact context ports cover HFAPI025 and original job
results; future unreviewed source changes still refuse export. Initial browser
typecheck passes. Logs remain under `.scratch/dbj-005/`.

Next concrete work: integrate frozen schema/engine/transport deliveries, exercise
real SQLite/process observations and original failed outcomes, complete typed
CLI/wire/format examples and Caddy/browser reconnect tests, then run the strict
web/build gate on the frozen package. No package acceptance or migration/cutover
claim is made by these interim focused checks.

Integrated the frozen12-file engine delivery
`.scratch/dbj-005-engine/.scratch/progress/engine-final-delivery.patch`
SHA2562fdb9624d9bc47de15be72993574ce10449dbacd021efd60aee3742dfce70146;
manifest SHA256ab10ce4d6666e3836303db475e372948240a649030e899859965bb7e1746ee9d.
All12 primary file hashes match that delivery. Its owned checks record65pass49.03s
and284domain-regression pass117.28s, plus retained initial failures and warnings.
The six production modules are unchanged from its preliminary delivery. Actual
SQL/process success and fixed partial-transfer failure retain real measured bytes,
unknown transfer totals and original outcome30 without invented verification.

Integrated the7-file schema/controller delivery
`.scratch/dbj-005-schema/.scratch/delivery.patch`
SHA25691d02abb970f6fa975502dfff05d8b239d71a3e5ac8c8e7780d8e06af65ced06;
manifest SHA256ce49541236297ef234920e5b06ebc5aff4bd22b30ad3fe8768c3bc0ae29bbf54.
Appended migration8, checksum
4d16373267b2367b76abf1863f03e9f71b4a03b784190756dfa0f4aeb2fd7877;
first7 checksums unchanged. Charged both new table families and prospectively
charged a new admission's permanent retention row; coalescing adds none. Shared
observation ownership now receives history expiration. Its original implementation
and every frozen delivery remain preserved. Integrated native cohort command:
`rtk proxy .venv/bin/python -B -m pytest tests/unit/test_job_observation_models.py tests/unit/test_job_progress_schema.py tests/unit/test_job_observation.py tests/unit/test_job_controller.py tests/unit/test_job_worker_progress.py tests/unit/test_job_progress_execution.py tests/unit/test_hub_progress.py tests/unit/test_job_worker.py tests/unit/test_job_execution.py -q --no-cov`
passes189tests78.38s in `.scratch/dbj-005/integrated-native-attempt-1.log`.

Review found a retention compatibility defect before acceptance: per-job writes
could delete a healthy history before discovering later corrupt evidence, and
unconditional current-attempt result validation rejected valid cancellation before
an attempt and historical schema6 known outcomes. The schema owner is restoring
complete batch validation/CAS without weakening the new public original-result
proof. Full default `pyrefly check` also caught2 new test annotations missed by
explicit-file checks; the failing output is retained and corrections are pending.
Targeted green checks do not supersede these findings or the final gate.

Integrated the7-file Python HTTP/client delivery
`.scratch/dbj-005-transport/.scratch/transport/python-delivery.patch`
SHA256e28263e4bb3b63fce1afb7ecc8d756a5266b9339d3fd2bfddc44b1358352eeaa;
manifest SHA2566188eded1019f0efc17a8372910698b36bc9697ee2a60c297f492ecec492b2b0.
Its owned150tests23.76s include actual TCP root/prefix, finite ASGI streams,
backpressure, privacy, lease release and typed client behavior. Root adds actual
CLI progress/events/result/watch commands and checks original classified exits
10/30/40, one observation deadline, exact decimal text and GET-only reconnect.
First integrated observation run recorded131pass/8fail10.90s: new CLI fixture
assertions omitted the configured `/management` prefix and assumed an unsupported
private fixture argument. Corrected those assertions; no runtime relaxation.
Attempt2 command
`rtk proxy .venv/bin/python -B -m pytest tests/unit/test_cli_job_observation.py tests/unit/test_cli_jobs.py tests/unit/test_job_observation_client.py tests/unit/test_durable_job_observation_api.py tests/unit/test_job_streams.py -q --no-cov`
passes139tests10.67s. Initial type check caught a CLI phase ordinal accessed on
the event instead of its typed data; corrected, targeted check now0errors.

Root HTTP/client review also found an optional completion-race refresh doing a
network GET inside the credential registry lock; correction and an independent
threaded privacy test are pending, alongside same-execution attempt-continuity
checks. The source review and actual failures remain required integration work.
Reviewed new API/source pins deliberately; no blind global pin refresh. Current
export/generation produce258types/99route modes. The initial guessed web test
filename produced NoTestsFound/exit1; corrected actual durable-job wire suite
passes14tests1.14s. Strict-gate helper preflight/order/failure controls pass98tests
3.88s; those fake-tool checks establish no Caddy/browser acceptance.

Retention correction integrated as a separate preserved3-file patch
`.scratch/dbj-005-schema/.scratch/retention-fix.patch`
SHA256fc199af8aa769271bdd13de37e6916c7b79fdad7003eb42f7c4ee2480f0bcb08;
manifest SHA2560dd2d175ea130d927ddbb3c8ba9adafd94fd18460faac312015122c91215a0e1.
It prevalidates complete eligible batches and compares every approval in one
transaction; current attempts retain full original-result proof, legacy known
Envelopes retain the prior byte/digest/run/exit predicate, and valid cancellation
before execution requires no result. It never promotes historical evidence into
current worker proof. Root integrated command
`rtk proxy .venv/bin/python -B -m pytest tests/unit/test_job_state.py tests/unit/test_job_observation.py tests/unit/test_job_progress_schema.py -q --no-cov`
passes87tests28.61s, including original corruption/CAS regressions and new mixed
batch tests. Full primary `pyrefly check` now0errors (30existing suppressions,
75baseline warnings); isolated-worktree explicit-file checks had ignored tests
under the existing `.scratch` policy, now accurately distinguished in evidence.

Client review correction2 integrated from
`.scratch/dbj-005-transport/.scratch/transport/python-review-delta-2.patch`
SHA256029e9dc94bccbf90dbe77757309774b6dc32e06bba344b48006667a09925c646.
The first correction was reviewed but never integrated: its direct state-edge
predicate would reject polling that legitimately missed intermediate states.
Correction2 uses bounded transitive reachability and tests claimed-to-terminal
observation plus terminal regression. It also proves real credential registration
on another thread while a completion refresh waits for HTTP, with no registry
lock spanning that wait. Same-execution observations cannot lose/rebind a sealed
attempt or regress epoch/heartbeat/counters. Root integrated client/CLI cohort
passes225tests11.44s; latest full primary types0errors with the same baseline.
Root CLI-only final follow-up passes24tests2.02s and preserves original exits.

Compatibility command
`rtk proxy .venv/bin/python -B -m pytest tests/unit/test_read_database.py tests/unit/test_job_attempt_schema.py tests/unit/test_job_schema.py tests/unit/test_job_protocol.py tests/unit/test_job_ipc.py tests/unit/test_job_models.py tests/unit/test_job_verification_models.py -q --no-cov -x`
passes577tests38.88s. Existing real-process regression command
`rtk proxy .venv/bin/python -B -m pytest tests/unit/test_job_protocol.py tests/unit/test_job_ipc.py tests/unit/test_job_worker.py tests/unit/test_job_worker_bootstrap.py tests/unit/test_database_job_process.py -q --no-cov -x`
passes88tests112.64s. These checks retain prior admission/process/read behavior;
they do not replace the final strict gate or pending built-browser/Caddy check.

Actual predecessor format drill passes with the retained tested schema7 wheel,
not a reconstructed old branch. Evidence is
`.scratch/dbj-005/schema7-refusal/format-compatibility-20261112T020731Z-857933a7/evidence.json`
SHA2569b2f8d8a5072c3c47b1bfd5d8ec831b9ff8e350480efd8bdb771ee13e3a7d082;
summary `.scratch/dbj-005/schema7-refusal/summary.json`
SHA25690d146a20d586ff1757eb09ff7b8d915198ffcf29ed23b55a6195dfb1f6224ad.
Actual isolated wheel import provenance is asserted. Wheel7 refuses owned schema8
with HFAPI023/domain20; all60tables, complete SQLite schema and identity PRAGMAs
remain logically identical before/after refusal/current8 reopen, digest
eb5c6e91fd41120a63cee15522184cb5682f600270ddc06eaecaed579733b94d.
All3 child processes exit0 and15 artifact hashes verify. Python3.14.6/SQLite3.53.1;
the same queued job, logical execution and paused epoch0 survive. The fixture
archive path is never created. No failed runtime drill attempts, production data,
host changes or future task implementation.

Next handoff: wire owner completes independent original-model corpus, new-only
goldens and browser semantic tests; schema owner now owns only the new functional
server fixture/safety tests, while transport owner completes the production
browser observer and Caddy helper. Root integrates those deliveries, updates
human links/examples, runs focused changed checks, freezes inputs and runs the
strict `scripts/check.sh --require-web --with-build` gate. No task6+ is loaded,
no new deployment profile is selectable and no package acceptance is claimed.

Independent wire/golden delivery integrated from
`.scratch/dbj-005-engine/.scratch/wire-progress/wire-delivery.patch`
SHA2562610d1fcf572ff168c293f791a8c76ec0d06a6d739850253b10fca82ec84b067;
validation SHA2564e2e20826955f6dd9aa963dc1fa75542ab4af806e57a5825e0f58243a7d56197.
It adds only four new schema goldens, preserving all36 existing raw golden hashes,
all12 engine delivery hashes and original intent/policy canonical bytes. The
independent handwritten corpus contains879 originals across258definitions and
99route modes, with2000 original-model refusals. New semantics test exact u64
text, overflow/spelling, unknown/known totals, ordering, scope, microsecond
heartbeat and contiguous replay/resync. Private peers require explicit progress
version1; no private capability proof enters public transport authority.

Owned wire failures remain in that validation manifest: incomplete initial
new-golden generation on a required null field, two fixture typing findings,
initial style diagnostics, an assertion of nonexistent route metadata, stale
corpus/module/query inventories, and a misplaced old Library negative assertion
which was restored unchanged. No negative guarantee or old golden was removed.
Root integrated Python command
`rtk proxy .venv/bin/python -B -m pytest tests/unit/test_web_wire_corpus.py tests/unit/test_job_wire.py tests/unit/test_job_protocol.py tests/unit/test_models.py tests/unit/test_wire_contracts.py tests/unit/test_config_wire.py -q --no-cov -x`
passes378tests39.52s. Root TypeScript originals/wire cohort passes2903tests8.11s;
full primary types remain0errors (30existing suppressions/75baseline warnings).

Documentation preflight1 recorded the pending functional helper/test links and
helper catalog before those isolated deliveries exist, plus an ADR phrase that
the audience checker classified as implementation chronology. Replaced that
phrase with actual supported-adapter/profile behavior; the contract is unchanged.
The helper links remain deliberately pending their owned source integration.
Architecture/security now explain finite observation, trust, privacy and shutdown
ownership; schema references link all four new golden examples. No legacy human
recovery or host-authority guide is deleted or silently relaxed.

Final browser and native functional integration checkpoints:

- Production browser partial3-file patch SHA25662f91620598b93f483a78997e714aaa04000250045cdd28d43f7a7e857739220, then archive-binding delta2 SHA25698bbb349fc9def4d2077ab15b2ca9678a6009968f246d7e035303ceea6e684b1 and reentrancy delta3 SHA256a22d631eb0483abff7e9d0cbdaa4123743bdee699085021f23d95c37f47c59be were integrated independently. Immutable item/version/known-pin delta4 SHA2560d219b1c5ee35aed20ad48b458bbb7fdc7847d437547fea13813753ceadae714 covers Python and browser across all execution identities, allowing only null-to-first-SHA resolution.
- Native fixture2-file patch SHA25649ec716a6b278b31f956fb87450ddabd58a0cbaddde6212ce02502ff26b4efd5 and manifest SHA256f3e4bbb1fea25743b1cca5584c19e9147cff14d5d3bfc500917809564c94f14f are integrated. Primary actual API/controller/worker/SQLite/fresh-CLI journeys pass2tests21.26s at root and `/management`. Its four failed attempts remain preserved; no production or installed isolation claim.
- Those real processes caught a client defect hidden by equal-time unit fixtures: a valid report completed24ms before its outer Envelope. The controller already accepts report completion at or before Envelope completion; the client incorrectly demanded equality. Python delta5 SHA256f8eec5c1b74d13077a84731268e8dd26bef4d97032773ec929cfc2d9fffab647 aligns that rule and retains all other bindings, including zero-exit error refusal. Actual earlier/future Sync/Verify regressions pass; root client/CLI cohort167tests6.87s.
- A shared temporary development-venv symlink let an isolated fixture `uv run` refresh primary editable metadata. The owner preserved/renamed that symlink and stopped shared-environment uv use. Root restored the primary locked environment with `rtk uv sync --locked --extra server --extra mcp` and asserted actual `hfcache`, `client_jobs` and `read_database` imports under primary `src/hfcache`. Subsequent runtime checks use explicit source paths; the final gate owns a stable primary environment. Scoped fixture source/hash evidence and the tooling attempt remain in its manifest.
- Browser read-only review found reentrant auth/cursor publication, invalid-cursor timer allocation, CR/LF cursor matching, archive-wrapper binding, setup revocation and immutable item/pin continuity defects; each has direct regressions. A later actual Caddy failure exposed the review's missed producer contract: repeated changed snapshots are legitimate within one stream. Browser delta6 SHA256f10255d46ed5a94f620ab190c8c25dc4c94a1054d360832be8f107e4446f0efb removes only that overbroad refusal and adds repeated-snapshot and unclaimed-to-registered snapshot/resync positives. Root43tests3.05s pass. Review addendum SHA256e9cb54d7c89bba66d6926f4577eff5e1656e85fce8655ab9d7e8fc685e5c5bf6 explicitly preserves the missed check and earlier conclusion, with no reviewer test execution claimed.
- Full web preflight before the last focused corrections passed4791 unit/component cases with no skips, coverage92.02% statements/88.08% branches/93.70% functions/93.67% lines. It is a preflight, not final input acceptance; final gate repeats the complete integrated web suite. Primary latest full types0errors (30existing suppressions/75baseline warnings), format1139files, lint and TypeScript checks pass.

Functional helper delivery7-file patch
SHA2568bac5093a9c75719182a0eaff685508120754ba98dc1707eea9b59ffcd9e2126
and manifest SHA256e1f1ab2f76c0c8c48a669ee609b1c3f2bf9d4ff2422681c76b80475169867585
retain12 attempts: owned readiness/short-socket setup, Node generated-runtime import,
async preconditions, fixture control grammar, incorrect helper CLI flags, bounded
evidence retention, epoch-resnapshot timing, the real duplicate-snapshot decoder
failure and concurrent-read observation timing. All failed logs and the initial
green run's actual limited scope remain preserved.

Root review required stronger acceptance than that initial helper: fallback
SIGKILL could otherwise look like successful cleanup, and a raw Node replay did
not prove the production observer handled a committed-frame disconnection.
Corrective harness-only delta7
SHA25617114e894d10db6e56c4113883eee08b1b533776bd7250624a7f72b1100b64c8,
manifest SHA2561e389fc50a1f4853b0ae5ab09189d08a2cf6a652ec36675833f3e5b9992df0b9,
requires acknowledged normal shutdown, actual watch/API exit0 without fallback
signals, intentional graceful Caddy termination without killing, stopped
API/control/database owner and worker exit0, plus original browser PID/start
closure. Primary polling and secondary real production SSE observers share actual
budgets and reach identical original Envelopes after a newly committed-frame EOF.
Fresh browser discovery still works with both storage getters throwing. No
synthetic wire or repeated POST is used. Its separate attempts13/14 and actual
negative process/11contradictory closure drills are preserved.

Root made those acceptance failures durable regression tests in
`tests/unit/test_job_observation_helper.py`:14tests1.99s include actual intentional
termination, unexpected termination even with exit0, forced killing, and eleven
invalid proof facts. Current helper/source scope retains all prior artifacts.
Primary final helper command:
`rtk proxy env PYTHONPATH=src .venv/bin/python scripts/check-web-job-observation-fixture.py --caddy /home/tyler/Projects/hfcache/.scratch/web-005-offline-inputs-6q_nipjw/caddy --certutil /home/tyler/Projects/hfcache/.scratch/dbr-008/functional-nss-tools-1/usr/bin/certutil --browser-cache /home/tyler/Projects/hfcache/web/.cache/ms-playwright --runtime-parent /home/tyler/Projects/hfcache/.scratch/dbj-005`
passes both prefixes. Result
`.scratch/web-read-fixture-s21tkpck/result.json`
SHA256f6abe87cb991fef04996930c05023231be3a98d78235dfdaaf26f84e33d96b62
records source acceptance only, one SyncPOST and one committed-frame EOF per
prefix, polling/SSE original-result agreement, valid graceful closure and removal
of the positively owned short runtime. Original result digests are
f672b2ee9fe57f0782590f9b425c97571cb4379f1e20a971685d3d1806603539
and f74ff1e20f43ec0694a1e5a408bd5c78cc24f4283ffc30be24e46059a5d0e4b2.

Documentation/helper validation now passes221 human documents/33helpers,
212safe-help/document/gate-control tests18.60s and independent read-only human
review SHA256b9754ea5e736e6cce583f31de8b3767aa9e818ad5024e5947912f9527fd5a2ee.
No source/schema/command drift is waived. The new helper was explicitly reviewed
and added to the safe-help allowlist; discovery alone does not authorize execution.

Strict gate attempt1 began2026-11-12T03:23UTC on1087 frozen inputs, manifest
`.scratch/dbj-005/gate-inputs-attempt-1.json`
SHA2561aa867bee343b082c09a2e8a104b5eed445d00704e64def5de24d21dcf8b3e75.
Exact command retains `PYTEST_ADDOPTS=-x` (stop at first failure, no skip), the
existing explicit Caddy/certutil/browser paths and owned runtime parent, then
`scripts/check.sh --require-web --with-build`. Log:
`.scratch/dbj-005/package-gate-attempt-1.log`. At03:27UTC the input check remains
unchanged and the12666-selected/52-excluded backend run is active after green
format/lint/types/docs. Do not edit frozen source or load task6 until acceptance.
Required remaining work: finish gate, verify input identity, retain actual tested
schema8 wheel, record exact final results/limitations, accept locally and commit;
then advance the existing selector and load only the newly eligible task.

Strict gate attempt1 failed at the JSON encoder's independent-original inventory:
`tests/unit/test_json_encoding.py:108` still expected251 definitions after the
reviewed transport expansion to258. Actual result is7238pass/1fail/52excluded
937.08s, exit1. Log SHA256ee2a41700424555f1ef87a85e47cfd74b17ce5cf75e5bee1ca907bf827fe10de.
The post-gate input verification confirms all1087 expected inputs unchanged,
manifest SHA2561aa867bee343b082c09a2e8a104b5eed445d00704e64def5de24d21dcf8b3e75.
No runtime behavior failed or was relaxed. Root updates only the exact reviewed
count to258; every original fixture still must match native bounded encoding
byte-for-byte and reject its one-byte-under bound. The whole JSON-encoding suite,
including500 generated native-JSON comparisons, is rerun. A read-only inventory
scan checks other old counts before the next full gate; unrelated hostname and
historical functional-suite constants remain untouched. The first gate/failure
and original frozen manifest are preserved, not overwritten.

The corrected complete JSON-encoding suite passes47tests5.94s, including all879
typed original fixtures, exact one-byte-under refusals and500 generated native
comparisons. Style checks pass; no encoder/runtime behavior changed. Independent
read-only search finds no other stale wire inventories. The remaining251 hostname
bound and93 historical functional-case prefix are unrelated and retained. Current
wire checks explicitly cover258definitions/879originals/99route modes; old golden
registration is dynamically exact and all36 prior raw bytes stay unchanged.
Strict gate attempt2 began2026-11-12T03:43UTC with the identical explicit tool
environment/command, new log `.scratch/dbj-005/package-gate-attempt-2.log`, frozen
manifest `.scratch/dbj-005/gate-inputs-attempt-2.json`
SHA25644cb84c746b6825a7ac47a274387254faf3e64a6b5cac71659a57e2c5a064cba.
The first manifest/log remain immutable. Task5 is still open; task6 remains unread.

Attempt2 reached and passed the corrected encoder test, then stopped on
`tests/unit/test_rest_security_gate.py:227`: the independent global authentication
inventory omitted the four new job GETs. Result9831pass/1fail/52excluded1295.31s,
exit1; log SHA256b037cd5d4be698db0f8f1e64ea45404813e15b0435dcc6a99ee43c12473fdbd4.
All1087 frozen inputs verify unchanged against manifest44cb84c7…a064cba.
Root adds the four exact paths, keeps exact73/72 registration counts, and joins
the independent four-row API observation table to the existing documented route
sets. The same explicit route inventory feeds adversarial bearer/role tests and
shared MCP acceptance; no authorization or runtime behavior is relaxed.

A broader read-only route/DTO/semantic/helper audit finds one additional test
coverage gap: missing-service refusal claimed every jobs route but exercised only
the original six. Its separate independent11-route set now includes verification
and all four new reads, checks actual registration exactly, and sends a valid
verification body before asserting503/no legacy fallback/no domain access.
The original six specialized encoding/privacy handoff tests remain intact; SSE
and original-result privacy are independently covered by their owned tests.
Initial type checking of the expanded test found3 BaseRoute attribute errors;
explicit Route/method assertions corrected the test typing without exclusions.
Full primary types return0errors (same30suppressions/75baseline warnings).
Complete REST security suite passes49tests19.45s. Broader REST security, durable
API, MCP acceptance and wire contract cohort passes111tests53.26s. Required
next action is the complete strict gate again on a new immutable source manifest.

The final explicit Route/method narrowing also passes the isolated missing-service
test1pass/15deselected7.83s. Attempt3 began2026-11-12T04:11UTC with unchanged
strict tool environment and `scripts/check.sh --require-web --with-build`;
log `.scratch/dbj-005/package-gate-attempt-3.log`, frozen1087-input manifest
`.scratch/dbj-005/gate-inputs-attempt-3.json`
SHA256e5a3877c3f1cec7ddfd9a07f97b2f0fe16f52ee640394038913fbc2bf54f4266.
Earlier gate attempts, focused failures, manifests and actual fixture artifacts
remain preserved. No runtime scope/permissions changed to make either inventory
check pass. Do not load task6 before this package is actually accepted.

Final read-only native observation/result/retention review records no concrete
correctness, crash-atomicity or authority mismatch in its bounded scope. Artifact
`.scratch/dbj-005/native-observation-final-review.json`, SHA256
`c0a7cbe4851b755f723ed5c7b4dd844edac6025576b94d7f2e3f66471877d117`,
records 13 source/contract hashes, native seal prerequisites, detached coherent
reads, exact original-result bindings and complete-batch retention/CAS reasoning.
This is static review, with no new test, installed isolation or privileged database
tamper-resistance claim. It changed neither frozen inputs nor the environment.

Attempt3 backend suite passes 12,666 tests, with 52 opt-in tests deselected, in
1,854.58s (30m54s). Both prior failing inventories now pass in the full suite.
Build, three locked installation profiles, strict web/browser/Caddy fixtures and
the separate wheel smoke suite remain pending; the task is not yet accepted.

Attempt3 subsequently failed in the real API React fixture, exit1. Its first
browser profile passed seven cases but the original-model roundtrip assertion
still expected 824 rather than 885 models (six unchanged static originals plus
879 reviewed Python corpus entries). The actual UI validated all 885 and refused
all four independent incorrect wires. This is another stale independent test
inventory, missed by the earlier audit, not a relaxed runtime condition. The
owned browser closed; retained evidence is
`.scratch/web-read-fixture-dis93b7z/root/browser.log`, its browser report/screenshot,
API evidence and `BLOCKED.json`. Gate log SHA256
`641062e107a8fe3aeb89419140a097ec48f4854da7ec33a4300f85ccfabdd281`;
all 1,087 inputs rehash unchanged against attempt3 manifest `e5a3877c…54f4266`.

Before that failure, build, all three locked installation profiles, generated
wire, lint, both TypeScript configurations, 4,426 web unit tests, 4,797 combined
unit/component tests, production build, 16 built Chromium cases and actual zoom
passed. No unit/component/browser case was skipped. Coverage is 92.15% statements
and 88.22% branches. Indexed Caddy, durable-job Caddy and separate wheel smoke
were not reached in this attempt. Root corrects only the explicit 824-to-885
assertion, preserves the four negative checks and exact corpus, and repeats the
complete real API fixture before starting a new frozen strict gate. A widened
read-only audit now includes end-to-end helper/browser assertions. Task6 remains
unread and task5 unaccepted; all three failed gates remain preserved.

After the one-line assertion correction, the complete real API fixture command
`rtk proxy env PLAYWRIGHT_BROWSERS_PATH=/home/tyler/Projects/hfcache/web/.cache/ms-playwright .venv/bin/python -B scripts/check-web-read-fixture.py`
passes eight root and eight `/management` cases, with no skips or retries and both
owned browsers closed. Evidence `.scratch/web-read-fixture-y7mmfdjb`; browser logs
SHA256 `55cbafe7c73e867f46497da889ac625f4ee47618387a52e08d898bcac6e95e14`
and `63e2a0e1e9c097273562300dccc282d1b5779cb40f98c73c1da90fa4ffc50036`.
The expanded static audit `.scratch/dbj-005/strict-browser-inventory-review.json`,
SHA256 `4bcddd10b270120cb2a7793eb819f42123de6a028b8e3a5ed92ea05317757e35`,
records 48 reviewed/search-covered hashes, independent 879+6 composition, the
earlier missed assertion, four unchanged refusals and no further stale assertion.
It executed no tests and changed no source.

Both later strict-gate Caddy fixtures also pass before the full restart, using the
same explicit Caddy/certutil/browser paths and owned runtime parent. Indexed log
`.scratch/dbj-005/indexed-caddy-preflight-attempt-1.log`, result
`.scratch/web-read-fixture-ku7fozhk/result.json` SHA256
`dc9c24a5a9af29f1e3e87a27cbe4530f28c839e42c1cb1ce1d49760387ee34ac`:
both prefixes pass with archive bytes preserved and all source/API/Caddy owners
closed. Durable log `.scratch/dbj-005/functional-primary-attempt-2.log`, result
`.scratch/web-read-fixture-tmcvf4j7/result.json` SHA256
`c4b5b1eaa9b639275e1eb1a45d0afa3175a3fe975d459003c9a94cb87111ea0b`:
both prefixes pass the complete polling/SSE/fresh-context/fresh-CLI workflow,
one-POST and graceful shutdown proofs. Both positively owned short runtimes were
removed. These remain source/owned fixture checks, not installed acceptance.

Attempt4 starts 2026-11-12T04:52UTC with the same strict command/tool environment;
log `.scratch/dbj-005/package-gate-attempt-4.log`, frozen 1,087-input manifest
`.scratch/dbj-005/gate-inputs-attempt-4.json` SHA256
`ef53d38b9d91c966db7a77879d9d5179c79e723b6b3411575edcd7cee9cb2b76`.
Only the explicit browser expected count changed since attempt3. No frozen source
edits, task acceptance or task6 loading are permitted while this gate is pending.

## Human documentation disposition

| Human owner | Disposition and reason |
| --- | --- |
| `docs/jobs.md` | Update common progress/reconnect guidance and linked advanced cursor/stream/retention reference. Explain measured work, unknown totals, original outcomes and historical retention without turning progress into authority. |
| `docs/api.md` | Update exact progress/events/stream/result routes, bounded query/header cursors, authorization, resync and result availability classifications. Preserve existing acceptance and history shapes. |
| `docs/api-client.md`, `docs/cli.md` | Update typed reads and GET-only observation, one deadline, original exit/result identity and fresh-session discovery. Keep admission separate and retain supported legacy client guidance. |
| `docs/schemas.md` | Update appended migration8, exact decimal strings, native scope/monotonicity, complete-batch retention, explicit private progress negotiation and four linked new-only goldens. Preserve all previous formats/checksums/goldens. |
| `docs/server.md`, `docs/security.md` | Update finite separate stream admission, short leases, privacy proof, authentication/reconnect and joined shutdown. Retain existing Caddy configuration and link primary streaming specifications; no host-security relaxation. |
| `docs/architecture.md`, `docs/invariants.md`, `docs/adr/decision-168.md` | Amend the existing architecture/INV025/decision168 with measurement and finite-observation guarantees; preserve decision identity and earlier safety rationale. No new unrelated architectural decision. |
| `docs/database-operations.md` | Update operator retention distinctions and a short existing-job observation path. Preserve backup/restore, owner-lock lineage and non-disposable authoritative-state requirements. |
| `docs/development.md`, `docs/scripts.md` | Update focused/native/browser validation guidance, strict helper gate and exact owned functional helper catalog. Source/helper links and the safe-help catalog pass the final checker; the complete helper executes successfully in gate4. |
| Existing web Operations, configuration and recovery guides | Retain: their normal product interface and protected legacy recovery/host effects are still supported, while the new source adapter is not yet deployment-selectable. A reusable observer does not replace those workflows. No historical original-handle or uncertainty requirement is deleted. |
| MCP, consumers, configuration reference and deployment guides | Retain: no MCP vocabulary, payload/consumer guarantee, configuration key, selected deployment or installed isolation claim changes in this package. Separate source qualification and rollout barriers remain mandatory. |

Final documentation acceptance passes the integrated audience/link/helper checker,
focused example/command checks and strict gate4. All human dispositions above are
complete. Retained historical pending notes describe their actual earlier state.

## Completion evidence

Accepted 2026-11-12 in this local commit, against reviewed base82d237b and the
unchanged 1,087-input attempt4 manifest. Exact final gate command is
`rtk proxy env PYTEST_ADDOPTS=-x HFCACHE_WEB_INDEXED_CADDY=/home/tyler/Projects/hfcache/.scratch/web-005-offline-inputs-6q_nipjw/caddy HFCACHE_WEB_INDEXED_CERTUTIL=/home/tyler/Projects/hfcache/.scratch/dbr-008/functional-nss-tools-1/usr/bin/certutil HFCACHE_WEB_INDEXED_RUNTIME_PARENT=/home/tyler/Projects/hfcache/.scratch/dbj-005 PLAYWRIGHT_BROWSERS_PATH=/home/tyler/Projects/hfcache/web/.cache/ms-playwright scripts/check.sh --require-web --with-build`.
Stop-on-first-failure selects no exclusions beyond the documented markers. Exit0:
12,666 backend tests/52 opt-in deselected in1,853.10s; 4,426 web unit tests17.63s;
4,797 combined tests80.84s; coverage92.15% statements/88.22% branches/93.84%
functions/93.79% lines; 16 built Chromium cases/no skips, actual zoom, root/prefix
real API and both Caddy fixtures; build/all three locked installation profiles;
16 wheel/CLI/catalog smoke tests49.08s. The build-only run deselects12,702 other
cases. Log `.scratch/dbj-005/package-gate-attempt-4.log`, SHA256
`b22b688461cca0227074a02555f83c84922c2044ae88ae641f9987a5f81d3c6e`.

Final indexed result `.scratch/web-read-fixture-cclhhu0t/result.json`, SHA256
`d1089570e467baf33660304f9e88ffddb2d6674592f78b8c5a20280b3fe594ac`,
preserves archive bytes and drains all owners. Final durable observation result
`.scratch/web-read-fixture-h_n5u6y9/result.json`, SHA256
`3275342b19de15c3a0dbb2a41e0efe5237dcd5a0626216bdbb1a9c35afca3bde`,
passes both prefixes and complete graceful shutdown proofs. Original result
digests are `c4e52f290a8c9f190d6c6fb1b16e0ae763691d837d93184d510644f3817c3385`
and `8b3eed085852b499a6670f1dcdedd4ef68070ebbad4f5ba3a2a57812978ff38e`.
Both short runtimes are positively removed. No source fixture grants installed
acceptance, and no required check was replaced by a static review or fake tool.

Retained actual tested schema8 wheel:
`.scratch/dbj-005/schema8-wheel-from-gate4/hfcache-0.3.4-py3-none-any.whl`,
SHA256 `c9587a5b2635ccabee4dc89dd411bab33e54257f3d4d6e567a06f41919977af6`.
All175 Python modules match the frozen primary source bytes; provenance
`.scratch/dbj-005/schema8-wheel-from-gate4/provenance.json`, SHA256
`11cf09efafda721b6b49caa1e0bce0cea3971d8cdd3c3af7109a29a27b8b67d7`,
binds the base, gate/input hashes and complete module map. Preserve this wheel
and every predecessor/failed attempt for later format and downgrade drills.

ADR168/INV025 and the affected contracts/dispositions accompany implementation.
No runtime dependency, archive consumer guarantee, fourteen-tool MCP surface,
credential/bootstrap/host authority or selected deployment changes. SQL authority
is still unselectable; recovery/cancellation/retry/scheduling, explicit migration/
cutover/restore and routine Save/Sync UI remain required subsequent stage2 work.
Cancellation before any attempt legitimately has no original domain Envelope;
the next package must handle its truthful compact outcome without fabricating one.
Migrated schedules remain disabled. Production/deployment/publication/installed
confinement/host/NAS actions require separate authorization; none performed here.
The selector advances to DBJ006 only after this acceptance; stage2 remains active,
stages3–5 draft, and the original goal continues through DBJ010.
