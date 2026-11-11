# DBR-007: Wire versioned REST, MCP and reader clients

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 1: Database-backed reads](../2026-11-10-plan-database-backed-reads.md) |
| Depends on | [DBR-006](dbr-006-indexed-queries.md) |
| Owner | Codex, authorized stage-1 execution |

## Outcome

Expose the indexed services without weakening authentication, tool scope or strict client compatibility.

## Required context

DBR-006; `api/app.py`, `api/catalog.py`, `api/mcp_reads.py`, `api/catalog_mcp_reads.py`, `wire_registry.py`; MCP adapters/example; API client/read DTOs; `docs/api.md`, `docs/mcp.md`, `docs/api-client.md`.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Add the contract-approved versioned REST read routes and bootstrap capability/profile description; preserve explicit legacy route behavior during transition.
2. Route all fourteen existing MCP tools to the indexed backend in indexed mode. Version the independent read wrapper/output schema and update the deterministic client accordingly; add no tool/resource/prompt or write authority.
3. Adapt API-backed reader clients to explicit supported read versions without local archive fallback. Preserve command submission and original-operation observers until stage 2.
4. Regenerate browser contracts using existing tooling and add independent semantic/negative fixtures. Do not weaken strict output validation to tolerate an accidental mixed profile.
5. Test whole-archive authorization, auth invalidation, response limits, redaction, error taxonomy, exact manifest/report identity and namespace/prefix handling.

## Acceptance criteria

- UI-capable REST, reader CLI and MCP agree on scope/results under the indexed contract.
- Old/mixed read clients fail explicitly or use a deliberately selected legacy profile; no silent semantic downgrade occurs.
- MCP remains fourteen read-only tools with no credential/command capability leakage.
- Base/REST-only/MCP installation profiles retain their documented boundaries.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update REST/MCP/client examples, compatibility and migration notes with tested commands. Explain application read-schema changes separately from MCP transport protocol negotiation.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

The table records required procedures and current execution evidence. Preserve
real test paths, exact commands and failed attempts as validation proceeds.
Use real SQLite/process/storage boundaries where the procedure requires them; mocks
do not prove those properties. Full details are in the
[testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Required procedure | Result | Evidence |
| --- | --- | --- | --- |
| Unit | DTO/profile versions, route binding, tool allowlist, capability separation and strict wire negatives. | passed | Primary MCP/API/client focused run 107 passed in21.15s. Profile/UI model run 163 passed in1.28s. Generated-wire negatives and integrated gate pending. |
| Integration | Authenticated actual app adapters and deterministic MCP negotiation/tool tests against real SQL fixtures, archive denied. | passed focused | Actual API matrix covers18 routes, startup handshake,4 prefix cases, principal cursor separation, credential rotation and current redaction. Nine API cases pass. All14 MCP tools pass under source denial. |
| Functional | Reader CLI and example MCP client through owned listeners, paging/outage/prefix/mixed-version refusal. | passed | Final primary API/listener command passed12 in30.97s. All14 tools, actual reader CLI/example subprocesses, both prefixes, stale source outage and mixed-profile refusal. Failed attempts preserved below. |
| Documentation | Contracts, local links/headings, examples and progressive disclosure. | passed | Updated API, MCP, client/CLI, TOML example, ADR167 and INV024.539 local links/headings resolve. Alignment and executable examples remain part of validation. |
| Repository gate | Strict web/build package gate under current development policy. | passed | `rtk proxy scripts/check.sh --require-web --with-build > .scratch/dbr-007/package-gate.log 2>&1`, reviewed source inputs captured before execution. Acceptance awaits the exact outcome. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated after DBR-006's recorded query and package validation. The shared
checkout retains all prior uncommitted stage-1 work and the original planning
bundle. The primary owns REST/app/bootstrap/wire integration and documentation.
Delegates implement MCP adapters, explicit reader-client profile support and
owned transport tests in separate scratch worktrees. Copy reviewed changes back
before integrated validation. Commands and operation observers retain their
existing authority and schema.

REST now has a separate authenticated schema-2 namespace. Startup constructs the
SQL capability and profile before initial import. Request scope uses the existing
principal method/class/subject and never reloads archive policy. MCP selects its
strict output schema with the profile and retains the14-name allowlist. UI
bootstrap carries the exact indexed descriptor or null for legacy. Reader clients
explicitly negotiate and retain schema-2 observations through aggregation.

The primary focused commands were `rtk uv run --locked --extra server --extra mcp
pytest tests/unit/test_indexed_mcp.py tests/unit/test_indexed_api.py
tests/unit/test_mcp_client.py tests/unit/test_mcp_client_security.py -q --tb=short
--basetemp .scratch/dbr-007/root-mcp-client-tests` (107 passed in21.15s), and the
matching command for `test_read_models.py test_ui_models.py` (163 passed in1.28s).
The earlier API/model combination passed155 in8.72s. Ruff and targeted Pyrefly
pass. These are development checks, with the strict package gate still pending.

Next finish strict generated wire/semantic integration and rerun the complete
package gate against frozen reviewed inputs. Then
review/copy all isolated work, record input identities and execute the package
gate. No production or installed acceptance is claimed.

### Transport checkpoint

The CLI parser regression is corrected with lexical `Path` parsing. Owned
listener attempt3 passed3 cases in24.42s, covering unprefixed and `/management`
TCP, four CLI command subprocesses, all14 MCP tools, bounded paging, the actual
example client and mixed-profile refusal. Every child denies archive/policy and
protected writer paths, including stat, and network connections beyond the
fixture listener. A renamed owned archive supplies stale/incomplete observations.
No operation receipt is created. This is source-runtime fixture evidence.

Preserve listener attempt1 (3 failed in8.45s, parser stat) and attempt2
(2 failed/1 passed in21.08s, an earlier example source snapshot still stored a
two-field pagination identity). The final example retains its entire indexed
identity tuple. Its focused MCP/client run passed98 in17.71s. The primary's
additional legacy/client regression run passed87 in11.02s. Full Pyrefly passed
with0 errors,30 suppressed and73 warnings. A format check found one copied test
fixture formatting delta, which was corrected. Two supplementary root command
attempts used a nonexistent `test_cli_bootstrap.py` path and the system Python
without this package installed, respectively. Neither executed validation. The
corrected locked-environment commands passed.

Human documentation dispositions are update for `api.md`, `api-client.md`,
`cli.md`, `mcp.md`, `invariants.md`, `decision-167.md` and the client TOML example.
The first four retain their orientation and common workflows, then link the
indexed contract and read-index operations reference. No human page is removed
or consolidated. ADR167 and INV024 retain their identities and extend their
enforcement links. Existing artifact, publication, authorization and operation
contracts remain applicable. `scripts/check-docs.py` passed218 human documents
and29 helpers. The539 affected-page local links and heading fragments resolve.

## Completion evidence

Completed2026-11-10 after the strict gate exited0 and all956 recorded inputs
were rehashed without changes or additions. Delivery is uncommitted at2488e71.
Versioned REST, explicit CLI profiles and all fourteen MCP tools serve schema2
observations through bounded indexed adapters. Strict generated browser transport
and the complete differential corpus support the next UI work package. Final
counts, source identity and failed attempts are recorded below. DBR-008 is eligible.

Primary transport verification used `rtk uv run --locked --extra server --extra
mcp pytest tests/unit/test_indexed_api.py
tests/unit/test_indexed_transport_acceptance.py -q --tb=short --basetemp
.scratch/dbr-007/root-transport-final` and passed **12 in30.97s**.
The complete format check passed1046 files and `git diff --check` passed.

### Visibility review checkpoint

Independent review reproduced a registered controller UUID in UI bootstrap, a
registered observation fingerprint in the human client notice, and an actual
authenticated REST visibility change between worker completion and response
rendering. Bootstrap now refuses changed strict metadata. The shared indexed
adapter rechecks current visibility after awaiting the worker. Indexed MCP
transport refuses a final visibility change before sending headers. Client
notice/JSON refusal regressions are being finalized. These findings remain in
the owned regression suite and carry no production evidence.

The primary bootstrap/model run passed166 in1.34s. A supplemental
API/bootstrap/legacy MCP transport command passed59 and failed4 in28.98s because
the chosen deeply nested basetemp exceeded the AF_UNIX socket-path limit. It is
being rerun with the shorter owned `.scratch/u7` base. The application did not
reach those four socket requests. No live socket or archive was selected.

The shorter supplemental transport run passed **63 in33.48s**. The primary
final visibility/client/API/bootstrap/listener run used `rtk uv run --locked
--extra server --extra mcp pytest tests/unit/test_indexed_client.py
tests/unit/test_indexed_api.py tests/unit/test_indexed_bootstrap.py
tests/unit/test_indexed_transport_visibility.py
tests/unit/test_indexed_transport_acceptance.py -q --tb=short --basetemp
.scratch/i7` and passed **48 in37.31s**. All1048 Python files pass format and
Ruff. Full Pyrefly passes with0 errors,30 suppressed and73 warnings. The client
now refuses unsafe indexed payloads before human or JSON output, retaining a
classified failed Envelope for protocol refusal. The current human link check
resolves540 local paths/heading fragments. Generated wire and package gate
remain pending.

The profile DTO now requires all seven descriptor fields, including when nested
in bootstrap. Startup supplies each fixed literal explicitly. Seven missing-field
negatives close implicit-default acceptance. The matching primary API/client/UI
model command passed **214 in9.86s**. Targeted Pyrefly passes with0 errors. The
independent UI bootstrap golden changes only by `read_profile: null`; its model
suite passed **186 in1.55s**. Archive/config/manifest/report durable goldens are
unchanged. Browser contract export and its independent corpus are being updated
together before the strict gate.

Strict generated transport integration now exports207 definitions and18 added
read routes, preserving all60 existing route records. The only changed existing
definition is the required nullable bootstrap `read_profile`. Primary contract,
client and API focused tests passed **79 in21.77s**. Actual SQL wire payloads
and strict negatives passed **31 in10.68s**. Both audited Python export and TS
generator drift checks pass. The bootstrap field reference in `schemas.md` is
updated alongside API/client documentation.

Wire development first refused unreviewed cursor/report-name regexes. They were
reviewed and admitted explicitly. Initial missing generated names, union typing
and lint errors were corrected, with final types/lint passing. A nonexistent
`test_wire_schema.py` command collected no tests; the corrected contract suite
passed. Browser review added explicit unpaged cursor refusal, requested facet-set
and page-size bounds, and classified profile archive mismatch. Final delegated
focused results were67 Python tests in21.68s and227 browser tests in1.70s.
The independent full differential corpus expansion is still required before the
strict gate starts.

The complete independent corpus contains540 positive examples covering all207
definitions and78 route modes, with2000 negatives covering all207 definitions.
Its primary corpus/real-SQL DTO run passed **37 in14.44s**. Strict TypeScript
fixture checks and the full backend type check pass. Two initial corpus-builder
probes had fixture Path/string and raw-model/wire-constructor mismatches and were
corrected.

The first complete browser unit preflight retained evidence under
`web/.artifacts/unit-OCH9QG` and failed one suite before test registration, with
1446 tests passing in15.91s. Its original-model corpus reader still capped
positive examples at512 and asserted179 definitions. The expanded corpus has540
examples and207 definitions. Updating those fixture-only assertions is required,
then the complete differential browser suite and strict package gate must pass.
Production decoder/response bounds stay part of their existing contracts.

### Current interruption handoff

All DBR-007 source and required documentation are integrated in the uncommitted
primary checkout. Exact profile, REST, CLI, MCP and generated schema contracts
are reviewed. The full browser unit run passed **3990 in21.35s**, with no skips,
retaining `web/.artifacts/unit-QMO9Ce/report.json`. Its focused differential
recheck passed2544 in4.43s. A preceding2543/1 fixture run had a scalar Library
facet input and was corrected to the actual repeated-query array. Lint, type,
format, audited export, generator drift and602 affected-page local links pass.
`schemas.md` is also an updated human-document disposition.

The strict package gate is starting at2026-11-11 03:17UTC (2026-11-10 local).
Its log is `.scratch/dbr-007/package-gate.log`; input identity and process handle
are retained alongside it. Await its owned handle, inspect every stage and
rehash the input manifest before accepting DBR-007. Resolve any failure and
record every attempt. Do not mark this task complete, select DBR-008 or load
its task until the required gate passes. All other stages remain draft.

### Package gate attempt1

The strict command exited1 after **10432 passed,1 failed,52 deselected in
1278.47s**. `test_docs_config_contract.py` correctly required the existing client
settings table to contain numeric settings only. The new enumerated read_profile
row violated that parsed table. Move the enum/default into configuration prose
and retain the numeric table contract. No application test failed. The script
stopped before wheel/web/build stages, which remain required. Exact failed log,
input manifest and process metadata are retained as
`.scratch/dbr-007/package-gate-attempt1.log`,
`package-inputs-attempt1.json` and `gate-handle-attempt1.json`.

The complete strict gate must rerun against a new recorded input manifest after
the documentation correction. DBR-007 remains in progress, and DBR-008 remains
ineligible.

### Package gate attempt2

After the numeric-setting documentation correction, the targeted documentation
contract suite passed27 in0.56s. The second strict gate passed **10433 backend
tests,52 deselected in1284.33s**, built0.3.4, and passed all three locked wheel
installation profiles. Web export, lint/types, strict fixture, sandbox/metadata,
unit/component and build stages reached their recorded results. Built source
Chromium then passed2 and failed14 in2.0min. The independent synthetic
`web/test/browser/source-fixture.ts` still omitted required `read_profile`, so
its startup correctly refused the fixture. The inert startup snapshot identifies
that cause. Keep the strict decoder and repair the legacy fixture with explicit
null. The isolated correction must pass all built-browser and zoom checks before
copying it back and rerunning the gate.

Exact logs, input hashes and process handles are retained as
`.scratch/dbr-007/package-gate-attempt2.log`,
`package-inputs-attempt2.json` and `gate-handle-attempt2.json`. Browser traces and
screenshots remain under `web/.artifacts/browser-Yn9qs3`. The real API React
fixture, zoom and final wheel smoke stages were not reached and remain required.
DBR-007 remains in progress, with the final strict gate still pending.

The isolated synthetic bootstrap correction passed all16 built Chromium cases
in50.1s and the actual 200%/320CSS zoom check, with sandbox enabled and owned
processes/listener closed. Only `source-fixture.ts` changes by explicit legacy
`read_profile: null`. That correction is copied back.

A separate primary real-HTTP tail preflight retained evidence under
`.scratch/web-read-fixture-tk7b1aoa` and failed its original-model browser page.
Its corpus reader still capped examples at512 and its expected status counted
380 originals. The expanded actual source corpus plus six literal goldens has
546 originals. The other actual service cases reached their pass results in the
retained report. Update only those test-page bounds/counts, then rerun the real
API fixture for both prefixes. This preflight avoids waiving a late gate check.
The separate wheel smoke preflight completed successfully; exact summary is
retained in `.scratch/dbr-007/wheel-smoke-preflight.log`.

The corrected real-HTTP fixture now bounds originals at1024, validates all546
actual originals and retains the four independently malformed cases with an
explicit negative limit4. Its isolated actual service run passed all8 tests at
root in13.4s and all8 under `/management` in11.7s, with116 actual observations
per profile and clean owned shutdown. Both fixture-only TypeScript files are
copied back. The primary wheel smoke preflight passed **16,10469 deselected
in55.57s**. The primary real-HTTP confirmation is running before the final
strict package attempt. Production decoder and service response bounds retain
their contracts.

### Current package-gate handoff, attempt3

All tail preflights now pass on the corrected fixtures. The primary real-HTTP
confirmation exited0, retaining `.scratch/web-read-fixture-yzko4w4v/SUMMARY.json`
and both listener-profile reports. This is source-runtime API/React evidence.
The three TypeScript fixture updates add legacy bootstrap null, accommodate the
expanded finite corpus and assert its exact546/4 roundtrip counts. The current
backend and production decoder implementation is the one that passed10433 tests
and both web unit/component sets in attempt2.

A new full `scripts/check.sh --require-web --with-build` run is starting, with
`.scratch/dbr-007/package-gate.log`, `package-inputs.json` and `gate-handle.json`
owning its exact candidate identity and process. Await that handle and rehash
all input files before marking DBR-007 complete. The earlier failed attempts
remain retained. DBR-008 remains pending until this required gate passes.

### Accepted package result

`rtk proxy scripts/check.sh --require-web --with-build >
.scratch/dbr-007/package-gate.log 2>&1` exited **0** on2026-11-10 local. It passed
**10433 Python tests,52 deselected in1280.26s**, lock/sync/format/lint/type and
218-human/29-helper documentation alignment,0.3.4 build and all three locked
wheel installation profiles. Web validation passed207 generated definitions,
23 sandbox and19 functional metadata cases,3990 unit and4350 combined tests,
**16 built Chromium cases in46.1s**, actual200%/320CSS zoom, the actual API/React
fixture for both prefixes, and **16 wheel smoke tests in50.19s**. No skipped
browser cases were accepted. The script reported all checks passed.

Final log SHA256
`cc7adead3846c3a93dcb055f3b707f3eb903b774416dc6f6e1298aeed75c6ca8`.
Input manifest `.scratch/dbr-007/package-inputs.json` SHA256
`1a9d2f07c5bce573a72d6170f8ebc4c26dceba9e1de2e2a73f06f3db050b1dc9`.
All956 paths match, with no added source inputs. The verification and actual
process handle are retained in `final-input-verification.json` and
`gate-handle.json`. Failed attempt1 log SHA256
`d181715a45057be8d8d738f3ab9126235588f4a3610ed85d390ef07cc5ad3d92`;
failed attempt2 log SHA256
`f870d4cab8dfe187ad4aec31fe362f760bfedf0cc26a8ae3b56a430b49d451bd`.
The corrections are the parsed documentation table and complete legacy/source
fixture updates, with strict required-field/version checks retained.

Human contracts and examples are current, with602 local links/fragments checked.
Only the independent UI bootstrap golden adds the required null descriptor.
Archive/configuration/publication/report durable formats retain their guarantees.
The source REST/CLI/MCP outage tests and installed-wheel smoke evidence support
this work package. Deployed Basic/Caddy/NFS service acceptance and production
performance require separately authorized operator work. Library UI cutover and
large-corpus stage measurements remain DBR-008/009 work, followed by DBR-010.
The stage remains active and later stages remain draft.
