# DBR-008: Switch Library and repository views to indexed reads

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 1: Database-backed reads](../2026-11-10-plan-database-backed-reads.md) |
| Depends on | [DBR-007](dbr-007-read-transports.md) |
| Owner | Codex, authorized stage-1 execution |

## Outcome

Make browser browsing responsive and understandable without exposing ingestion machinery as a normal workflow.

## Required context

DBR-007; `web/src/library/`, `web/src/repository/`, `web/src/state/`, generated wire boundary; `docs/web-ui/library.md`, repository details and troubleshooting; documentation-maintenance.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Consume the composed library response and exact-publication detail APIs using generated validated types. Reduce ordinary page loads to one library request plus explicitly separate detail pages.
2. Show concise initial-indexing, stale, unavailable-target and incomplete-coverage states; put timestamps/provenance details in labelled disclosures. Do not label an incomplete index as an empty archive.
3. Preserve search/tag/technical filter meaning, bookmarks, sorting/page state and exact publication joins. Handle a stale cursor with at most one explained restart.
4. Keep session-scoped caching and late-response fences; clear private evidence on auth/authority changes. No background page scan, hidden rebuild or automatic job submission.
5. Preserve accessibility, keyboard/focus/zoom/mobile behavior and truthful logical-byte displays. Keep existing jobs/configuration recovery behavior unchanged until its owning stage.

## Acceptance criteria

- Normal Library pagination no longer assembles independent filesystem-backed enrichment responses.
- A target outage leaves last-known data usable with visible age/status and no hidden fallback.
- Browser session changes cannot display another scope's cached rows or apply late responses.
- The changed pages work with the production build and real indexed API, not only mocked components.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update Library/details/troubleshooting guides alongside UI text. Replace unnecessary scan mechanics with task instructions; retain indexed versus legacy distinctions in linked reference sections.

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
| Unit | Test store/query state, freshness rendering logic, bookmarks, exact identity and bounded cursor retry. | passed | Primary `rtk proxy pnpm --dir web run test:unit` passed 4033 tests in 48.72s. Focused SQL/API/model and state results below. |
| Integration | Run components against validated fixture DTOs and real API read-fixture integration, including auth invalidation and corrupt responses. | passed | Primary `rtk proxy pnpm --dir web run test:component` attempt 2 passed 4404 tests in 80.87s, zero skips. Coverage statements 92.47%, branches 88.98%, functions 93.71%, lines 94.07%. Real API browser and corrupted/auth replies are also exercised by the owned functional fixture. |
| Functional | Exercise built UI Library/detail/files in owned Caddy/API fixtures during blocked reconciliation; verify keyboard/mobile/zoom/accessibility workflows. | passed | Primary `check-web-indexed-fixture.py` attempt 2 passed root in 26.9s and `/management` in 25.3s. Exact command and owned scope below. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed | 83 focused documentation tests in 8.55s, 218 human documents/30 helpers aligned, 152 local links/39 anchors, ten shell-fence syntax checks and two actual bookmark roundtrips. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | Attempt 2 exited 0 with all web/build stages. 10461 Python, 4033 web unit/4404 combined, 16 Chromium, both real API fixtures, actual zoom and 16 wheel tests passed. All 973 input paths rehash unchanged. Attempt 1 is retained below. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated after DBR-007's accepted strict web/build gate and unchanged input
verification. The primary checkout retains the complete uncommitted stage-1 work
and original planning bundle. Next inspect current Library/repository/session
composition and human guides, then assign isolated ownership for UI reads,
freshness presentation and real built-UI acceptance. Keep command/configuration
and original-operation authority in its current v1 contracts.

### 2026-11-11 implementation checkpoint

Implementation is in the primary uncommitted checkout. Isolated Library and
repository worktrees are frozen after their owned validation. The shared query
store now retains the complete schema-2 observation, charges encoded evidence
once, and fences profile/controller/archive/target and retired-session replies.
The bootstrap requires deliberate reload when read profiles change. Existing
configuration, operation and host-status callers retain explicit legacy results.

Library uses one composed indexed request with page-scoped typed row facts,
including exact current/representative publications. Ordinary loads, refreshes
and page transitions issue one GET. Optional tag paging obtains its dedicated
cursor with two bounded requests initially and one subsequently. Repository
views have separate bounded header/files/dependencies/report slots. Immutable
headers and report identities are compared across pages, and report provenance
proof remains charged to the shared retention budget. No database migration or
new runtime dependency accompanies these UI changes.

Initial import now has stable `HFAPI024`/503 because the existing four-field
problem contract has no extension context. Other unavailable-index responses
retain their existing classification. Visible observation text, reconciliation
time and incomplete coverage precede an optional provenance disclosure. INV-024
and ADR-167 are amended with these profile, coherence and presentation rules.
The browser contract export has 209 definitions and 556 positive/2000 negative
independent wire fixtures.

Owned validation so far includes 98 Library Python tests, 136 focused Library
browser tests, 2574 differential/wire tests, an 84-test repository regression
run and a final 16-test repository run. Root query/API/taxonomy tests passed
76 in 17.38s. Shared observation/query/bootstrap tests passed 18 in 5.46s, and
the composed indexed UI selection passed 35 in 5.04s. Full TypeScript checks,
owned lint, source export and generation checks passed. Final package validation
is still required after integration of the functional helper and documentation.

The isolated production-build fixture passed through real Caddy 2.11.7, trusted
private TLS and actual API Basic authentication at root and `/management`.
Attempt 5 exercised one Library GET per ordinary transition, exact detail/files
digests, genuine initial import, incomplete metadata, blocked reconciliation,
auth retirement, keyboard/mobile and actual 200% browser zoom at 320 CSS pixels.
Both prefix runs passed with zero retries/skips, zero Axe violations, no external
requests or page errors, no hidden job POST, three actual source calls each and
zero denied request-path source accesses. Owned source/API/Caddy/browser drain
and preservation of original synthetic archive bytes passed. Evidence is under
`.scratch/dbr-008/functional-worktree/.scratch/indexed-ui-attempt-5`.
This proves an owned source fixture, with primary-tree repetition and the full
strict gate pending. It establishes no installed or production acceptance.

Retained functional attempts 1–4 failed on an unsupported Node JSON import,
overlong Chromium Unix-socket path, an initial-state timing assumption and an
incorrect test locator respectively. The runner now uses independently projected
expected data, a short positively owned runtime leaf and a declared finite
collector timeout. Every attempt retained its logs and confirmed drain/archive
preservation. Unit preflights also exposed stale fixture counters, an actual
legacy dispose-notification regression, strict timestamp/optional-property
fixtures and assertion locator mismatches. Corrections and passing reruns are
retained in the owned worktree evidence. These attempts are not acceptance passes.

Human guides for Library, repository details and troubleshooting are updated
alongside API/CLI, invariant and ADR contracts. Valid legacy read and navigation
requirements remain in linked reference sections. Development/helper guidance,
final link/example validation, primary Caddy repetition and the package gate
remain next. All global locks/state/socket/config paths in the new fixture are
redirected into owned local state before startup. No live archive, mount,
security, deployment or publication action is part of this work package.

### Primary integration and acceptance preflight

The primary repetition used this exact command, with output retained in
`.scratch/dbr-008/primary-indexed-ui-attempt-2.log` and its named workspace.

```bash
rtk proxy env PYTHONPATH=/home/tyler/Projects/hfcache/src:/home/tyler/Projects/hfcache \
  .venv/bin/python scripts/check-web-indexed-fixture.py \
  --caddy /home/tyler/Projects/hfcache/.scratch/web-005-offline-inputs-6q_nipjw/caddy \
  --certutil /home/tyler/Projects/hfcache/.scratch/dbr-008/functional-nss-tools-1/usr/bin/certutil \
  --browser-cache /home/tyler/Projects/hfcache/web/.cache/ms-playwright \
  --runtime-parent /home/tyler/Projects/hfcache/.scratch/dbr-008 \
  --workspace .scratch/dbr-008/primary-indexed-ui-attempt-2
```

Both real profiles recorded 28 requests, three source calls, zero source denials,
complete source/API/Caddy/browser drain, preserved original archive bytes and
removal of the positively owned short runtime leaf. The test's delayed reply
and 401 are explicit post-service negative faults. Actual native Basic challenge,
TLS validation, SQL and UI responses provide the successful path. This does not
claim credential rotation or installed deployment acceptance. Tool hashes are
recorded in `result.json`. Caddy SHA256 is
`678ade3bfc088749c81a681adc603333ee0bb023b6a6cfe3c0f58bef8ff854e9`.
NSS `certutil` SHA256 is
`b8421061caa68413f7913a2651a177a56d13cc55ccaf86a1cc8bfd2c182d5e03`.
The latter was extracted only into owned scratch from the signature-verified
official CentOS Stream 10 nss-tools 3.124.0-5.el10 RPM, whose SHA256 is
`dc51d5295a963ed993b7ff087ee46c223e9ef70a637565ff7f07fcde7fc97b63`.
Neither tool was installed or used to change host trust/security.

Primary attempt 1 failed its initial-state assertion during overlapping heavy
checks after the bounded collector had already timed out. The UI correctly
displayed unavailable/HFAPI009. All owned drain and archive preservation checks
passed. Sequential attempt 2 above passed. The first combined component preflight
was signalled at its existing 120-second subprocess deadline while other heavy
checks overlapped. It is retained as exit 143 with no acceptance claim. Sequential
attempt 2 passed within the original deadline, with unchanged thresholds.

Review found that a retained observation could hide a subsequent 503 status.
The presentation now gives the latest availability status precedence while
retaining the earlier evidence's timestamp/coverage/provenance. Its five component
regressions passed. The first full web lint exposed four strict findings, fixed
with typed time-label tuples, generated default-target literal guarantees and
an explicit void test callback. The new helper was added to the existing explicit
help-mode registry after the documentation checker correctly refused its omission.
The next full lint found the functional runner's callback-mutated primitive flag
was narrowed to its initial literal. It now uses the same mutable lifecycle-record
pattern as the existing browser runner, retaining timeout refusal semantics.

The guarded helper preflight failed 1/139 because the example MCP client's eager
FastMCP import read `.env` before `--help`. SDK imports now occur only when making
the runtime client. A new actual-main help regression forbids that import, and
239 gate/help/MCP tests passed in 22.88s. This preserves the existing fourteen-tool
allowlist and indexed profile behavior. The functional gate hook's first isolated
unit attempt failed 33/86 on malformed shell continuations, corrected before
integration. Its next 86/86 passed in 2.63s. These failures remain in their logs.

Human-document dispositions are update for `docs/web-ui/library.md`, repository
details, troubleshooting, `docs/api.md`, `docs/cli.md`, `docs/development.md`,
`docs/scripts.md`, INV-024 and ADR-167. No human page is deleted or consolidated.
Legacy enrichment/window/consumer requirements remain in linked reference
sections. Common workflows name actual controls and qualify tag changes by
background reconciliation. Development documents the owned Caddy/TLS/Basic/SQL
fixture and required tool paths, while the script catalog records inputs/effects.
The new helper is part of `--require-web`. No test dependency or runtime dependency
was added. Documentation checks are retained in
`.scratch/dbr-008/docs-acceptance-{pytest,checker,links-examples,indexed-helper-help,bookmarks}.log`.
The exact focused documentation command was
`rtk uv run --locked --extra server --extra mcp pytest tests/unit/test_docs_alignment.py tests/unit/test_docs_config_contract.py tests/unit/test_docs_migration.py -q`.

Next freeze and hash non-agent gate inputs, run the strict web/build package gate
with explicit owned Caddy/certutil paths, then verify its inputs and full tail.
Task completion and DBR-009 activation remain dependent on that pass.

Strict package gate attempt 1 started at `2026-11-11T05:39:55Z` with source frozen.
Its command is `scripts/check.sh --require-web --with-build`, prefixed by
`rtk proxy env` selecting the exact Caddy/certutil/browser-cache/runtime-parent
paths shown above. Output is `.scratch/dbr-008/package-gate-attempt-1.log` and the
running unified-exec session is `54635`. The 973-file non-agent input manifest is
`.scratch/dbr-008/package-inputs.json`, SHA256
`ea739e3865d738db4aae88986d844751bd3b551466fe152ba6e93e0eee8d571f`.
Base commit remains `2488e71`, with stage work explicitly uncommitted. Canonical
agent records remain mutable during validation and are excluded from that source
manifest. Final exit/tail/input verification is pending.

Attempt 1 exited 1 after 10461 Python passes/52 deselections in 1265.02s, successful
distribution build and all three locked wheel-installation profiles, generated
contracts/lint/types/strictness/sandbox/functional-metadata checks, 4033 unit and
4404 combined browser passes with required coverage, 16 built Chromium passes
in 46.2s, actual 200%/320-CSS-pixel zoom, and the real API React read fixture.
The new indexed helper then failed before API/collector startup because `uv run`
already included `src/` on `sys.path`, causing its combined conditional to omit
the repository root needed for its test-fixture imports. Direct preflight had
explicitly included both paths. This was a helper defect. Runtime setup now adds
both repository paths unconditionally before source-fixture imports. Ruff and
format checks pass. The exact gate-mode `uv run --locked --extra server --extra mcp
python scripts/check-web-indexed-fixture.py` rerun is being exercised without an
explicit `PYTHONPATH`, retaining primary attempt 3 logs/workspace. The only changed
non-agent input after attempt 1 is this helper. Original input manifest is retained
as `package-inputs-attempt-1.json`. Failed gate log SHA256 is
`f36c289e49203e3de3a65f2e22d60177fe202199a85fca7ba07d534f8e09d227`.
The final `-m build` stage was unperformed in that failed gate.

The normal-entry primary functional attempt 3 passed both prefixes without
`PYTHONPATH` assistance. Strict gate attempt 2 started at
`2026-11-11T06:09:39Z`, exact flags/tool environment unchanged, session `47150`.
Its log is `.scratch/dbr-008/package-gate-attempt-2.log`. Updated 973-file input
manifest SHA256 is
`864eca00f8865d64dbb7a0f7dfa047c35638ccf4c31f6a66b5365ac1706e4ac2`.
Source is frozen again. Final exit/tail/input verification is pending.

## Completion evidence

Completed 2026-11-11 after strict gate attempt 2 exited 0. Python passed 10461 tests
with 52 marked tests deselected in 1274.16s. All three locked wheel-installation
profiles passed. Browser checks passed 4033 unit and 4404 combined tests with the
coverage percentages above, all 209 contract definitions, strictness/sandbox/
functional-metadata checks, production build, 16 source Chromium tests in 45.3s,
actual 200%/320-CSS-pixel zoom, real API React reads, and the new real Caddy/TLS/
Basic/SQLite fixture at both prefixes. The final wheel smoke passed 16 tests in
42.26s. The full log ends `all checks passed` and SHA256 is
`33cb643e27646047d9115ba09fb55c370d917c4ca39df8bc5f0fad9f15b396ef`.

All 973 non-agent inputs match the frozen manifest SHA256
`864eca00f8865d64dbb7a0f7dfa047c35638ccf4c31f6a66b5365ac1706e4ac2`,
with no changed or added paths. Verification is retained in
`.scratch/dbr-008/final-input-verification.json`. The integrated indexed fixture
is `.scratch/web-read-fixture-urxs6za3`, and the real API React fixture is
`.scratch/web-read-fixture-mnvikozn`. Failure evidence and exact commands remain
above. Base commit is `2488e71`, and delivery remains explicitly uncommitted.

Human-document dispositions/link/example checks are recorded in this task.
Installed native/rootless rollout and production measurements remain separately
authorized actions, with no claim from owned fixtures. DBR-009 is the next eligible
task. Keep later stages draft, current file/operation authority and global archive
mutation exclusion. Stage acceptance still depends on DBR-009 and DBR-010.
