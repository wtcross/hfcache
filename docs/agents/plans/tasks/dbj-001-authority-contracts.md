# DBJ-001: Specify database-owned intent and job lifecycle

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBR-010](dbr-010-read-stage-acceptance.md) |
| Owner | Codex, authorized stage-2 execution |

## Outcome

Define the authority cutover, supported job state machine and normal user workflows before replacing legacy behavior.

## Required context

DBR-010; `config.py`, `api/operations.py`, `api/runner.py`, `api/intents.py`, protected configuration/host outcomes; `docs/configuration.md`, `docs/job-recovery.md`, ADRs 114/115/164 and their current amendments; recovery reference.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Inventory all current configuration writers, command admissions, scheduled clients, private verifier state and host-effect stores. Identify which remain deployment-only or legacy history.
2. Specify job/item/attempt states and allowed transitions, immutable command fields, principal/idempotency scope, retry/cancel semantics and exact outcome/report mapping.
3. Define database authority selection, legacy request namespaces, schedule handoff and missing-database refusal; explicitly supersede the non-resuming policy where new jobs require it.
4. Define the normal Library/Jobs/Settings experience and a scoped advanced legacy recovery path; do not make browser local storage a submission prerequisite.
5. Allocate needed ADRs and update the invariant/contract relationships. Settle sensitive-field exclusion and worker authority before storing command bodies.

## Acceptance criteria

- Every current mutating route/store has a cutover or retained-authority disposition.
- Crash/retry/cancel transitions and legacy unknown outcomes have explicit, testable semantics.
- Protected bootstrap and editable product intent are clearly separated.
- The plan retains global archive serialization and no new MCP capabilities.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update configuration/jobs/API/security/recovery contracts and related ADRs. Establish the user-document replacement map; do not publish unimplemented workflow steps as already available.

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
| Unit | Add transition/DTO contract fixtures including invalid states, secret-bearing commands and legacy-namespace refusal. | passed | Final owned attempt4:406 passed; lifecycle/strict intent/golden fixtures and legacy exact-result mappings. |
| Integration | Inventory representative actual legacy fixtures and map their admissions/results/host effects to proposed persisted records without executing them. | passed | Actual receipt/result, configuration-helper and unknown schedule/observer outcome fixtures mapped without execution; real SQLite/process/backup regressions in406-pass selection. |
| Functional | Walk Save, Sync, reconnect, retry-failed-items and inspect-legacy-history scenarios as acceptance cases with precise expected UI outcomes. | passed | Contract walkthrough below specifies precise Save/Sync/reconnect/retry/history outcomes; runtime profile explicitly unavailable, no built-UI result claimed. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed |20 human pages (2create/18update/0retire),1306 local links and221-human-document/32-helper alignment. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | `rtk proxy scripts/check.sh` attempt3 exits0;11280 passed/52 opt-in deselected; build and all3 wheel profiles pass. Strict web/build remains integrated stage acceptance. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated 2026-11-11 on clean main `01f94de`; DBR-010 completed and selector idle.
No scoped AGENTS files exist below the root. Preserve stage1 four-migration schema,
read profiles and legacy recovery. Root owns contracts, typed lifecycle fixtures,
tests and this canonical record; parallel audit is read-only. No authority cutover
or deployment occurs in this contract package. Next: inventory mutation stores,
settle the closed state/intent model and validate contracts against owned fixtures.

## Completion evidence

Completed 2026-11-11 as a contract package based on clean main `01f94de`; final
source and validation identities below. Delivery is a coherent local commit after
checks; no publication/deployment authority. DBJ-002 is the next eligible task.

### Reconciled authority inventory

Actual baseline `01f94de` has four accepted checksummed migrations and one local
SQLite owner. The existing `configured_intent` is generation-scoped derived data;
new authoritative tables must be appended. TOML remains authoritative in the
currently selectable profiles until DBJ-007 cutover. No runtime mode was enabled.

| Writer/store | Disposition at explicit cutover |
| --- | --- |
| `config.py`, `server_config.py:InstalledPolicy` | SQL product intent/policy with versions; root/UUID, endpoint trust, credentials and listener/database/host bindings remain protected bootstrap. |
| `api/configuration.py`, `host_configuration.py` | SQL Save replaces routine managed installation; freeze legacy installer. Preserve `.configuration.lock`, pending/application/candidate/backup evidence and independent exact installed confirmation. |
| `api/commands.py`, `api/runner.py`, `api/operations.py` | Atomic SQL command/binding/job/items/event replaces receipt admission and volatile closures. Compatibility routes delegate or refuse, never admit independently. |
| Sync, saved plan, diagnostics, verification | Closed typed commands with frozen versions; no arbitrary candidate/credential/path. Candidate syntax validation remains pure and deployment changes remain protected. |
| `api/maintenance.py` | Prune/purge/recovery/quarantine preview/apply and repair delegate to selected admission; previews grant no apply permission. Initialization stays protected deployment-only, excluded from resumable jobs. |
| `api/catalog_refresh.py` | SQL admission; preserve global archive serialization and offline scope. |
| `api/host_actions.py`, `api/host_routes.py` | Protected schedule/observer effects retain independent fixed helper authorization/outcomes. No generic worker replay; old calendar controls freeze for application schedule handoff. |
| `.host-actions`, lock/pending, timer drop-ins/backups | Preserve effect provenance and unresolved barriers; transmitted effects require actual acknowledgement/reconciliation. |
| `api/intents.py`, `intent_routes.py`, `intent_activation.py` | Preserve permanent legacy namespaces/fences and reviewed retirement; missing old history never makes work new. |
| Public OperationStore receipts/results | Exact valid terminal history preserves domain IDs/Envelope. Queued/interrupted/missing outcomes import unknown and non-runnable. |
| `verification_worker.py`, `verification_executor.py` private store | Retain credential-free/no-IP verifier and independent evidence; typed frozen-policy bridge without SQL/Hub authority. |
| `scheduled_client.py`, sync/verify systemd timers/services | Drain/freeze legacy timers and observers before cutover; import disabled schedules. Original handles remain historical evidence. |
| `web/src/state/operation-registry.ts` | Advanced legacy history only. Normal Save/Sync/list/detail/reconnect cannot depend on storage readiness. |
| Release installers, container service and protected host helper | Explicit selected-authority, drain and downgrade barriers; retain credential, confinement and host profile boundaries. |

Legacy bearer key digest/class and Basic stable-subject domains are unchanged;
new `jobs-v1` bindings are separate. Existing config fingerprint excludes tags,
so accepted work needs complete resource versions/policy, not fingerprint alone.
Fresh authorization still precedes execution. SQL leases never replace companion
flocks, actual worker/process exit or independent helper-outcome reconciliation.

### Contract walkthrough and document disposition

`docs/jobs.md` is the canonical exact job reference (create), with explicit
not-yet-selectable availability. It owns Save versus Sync, idempotency, lifecycle,
retry/cancel/reconnect and preservation semantics. Update configuration/API/server/
security/schemas/job-recovery and architecture with scoped contract pointers;
update invariant register INV-025, ADR168 and affected ADR109/114/115/164/167,
AD12/FW01/systemd scheduling without deleting rationale. Retain all existing web
how-tos, operations/recovery/helper procedures and human navigation until runtime
replacement exists. No human page or execution history is retired. Later UI/API
packages must replace pending-profile wording only after their behavior is tested.

Contract walkthrough expectations (not a built-UI result): Save while Hub/storage
unavailable retains versioned intent without a job; Sync freezes the saved version;
fresh authentication lists that same ID without local storage; failed-item retry
links a new job retaining resolved SHAs; advanced legacy history shows unknown
without replay controls. Prepared publication cancellation first reconciles exact
effects, and surviving publishers block reassignment despite expired SQL leases.

### Validation attempts

2026-11-11, dirty package based on `01f94de`, owned fixture tests only:

- Focused attempt1: `rtk uv run --locked --extra server --extra mcp pytest
  tests/unit/test_job_contract.py tests/unit/test_models.py -q`: 3 failed/222
  passed, because ConfigApplicationOutcome has `model_dump_json`, not `to_json`.
  Fixed test fixture serialization; no product runtime failure. Log
  `.scratch/dbj-001/focused-attempt-1.log` retained.
- Attempt2 same command: 232 passed in7.72s, log
  `.scratch/dbj-001/focused-attempt-2.log`. Includes closed lifecycle matrices,
  namespace/secret/host-field negatives, frozen version/SHA scope, legacy receipt/
  helper history parsing, strict retention negatives and hidden validation input.
- Independent locked probe found `maximum_revisions=3.0` accepted by initial
  Literal; reuse existing strict Retention validator and six negatives. Review
  also added publication_mode, durable cancellation-latch contract, reconciled
  cancellation path and FW01/architecture amendments.
- Ruff first pass exposed line wrapping, broad pytest.raises and runtime Pydantic
  import lint. Formatting/import fixes and explicit match/TC001 rationale applied.
- Targeted Pyrefly attempt1:0 errors (`.scratch/dbj-001/types-attempt-1.log`).
- Documentation attempt1 failed on rendered compact `jobsINV-025`; add a prose
  separator without weakening the checker. Log `.scratch/dbj-001/docs-attempt-1.log`.

Next run final focused/legacy-real-file/backup coverage, link and human-document
alignment checks, then the repository gate. DBJ-001 remains in_progress until
observed checks pass. No stage-2 runtime acceptance, migration or UI success is
claimed by this contract package.

Package gate attempt1 (`rtk proxy scripts/check.sh`) failed during full Pyrefly:
0 product errors; two test read-only assignments (intentional frozen-model
negatives) were rejected statically. Replace those assignments with explicit
runtime setattr probes, retaining Pydantic refusal assertions. The target-only
Pyrefly command had not checked tests. Full original log retained at
`.scratch/dbj-001/package-gate-attempt-1.log`; no pytest/build result is claimed.

Final review found a contract-fixture flaw: initial LegacyJobEvidence permitted
known terminal outcomes with null domain identity, and the representative queued
fixture was assigned artificial terminal labels. Gate attempt2 was interrupted
(exit130 during pytest) to correct this; it is not a passing gate. New mapping
requires matching exact receipt/result bytes, digest, run ID and exit outcome;
missing result and nonterminal receipts remain unknown. Add independent unknown
schedule/observer helper outcome fixtures. Preserve the interrupted gate log and
rerun final inputs. Link attempt1 used system Python without markdown_it and
failed before link inspection; rerun through the locked development environment.

Final focused owned attempt4 passed406 in13.91s; whole-project Pyrefly0errors
(30 existing suppressions/75 warnings). Locked link attempt2 resolves1305 local
links with no missing paths, and wire export matches audited sources. Independent
read-only final review found no further contract/model blocker. Gate attempt3
has passed lock/sync, format, lint, types and documentation and is running11280
selected tests/52 opt-in deselected. During pytest, ADR-index-only cleanup moves
its new topic row out of the numbered table and adds numbered168; rerun affected
documentation/link checks and record the source-input diff after the gate.

### Final acceptance and handoff

`rtk proxy scripts/check.sh` attempt3 exited0 on2026-11-11. Lock/sync,
format/lint, whole-project Pyrefly0errors (30 existing suppressions/75 warnings),
document alignment221human documents/32helpers,11280 Python tests/52 opt-in
excluded in1309.81s, source/wheel build and locked base/server/server+MCP
installation/import/help/version all pass. The backend gate explicitly omits
web acceptance; no browser behavior changed. Exported browser IR matches audited
sources. Integrated strict `--require-web --with-build` remains DBJ-010 authority.

Final focused command is `rtk uv run --locked --extra server --extra mcp pytest
tests/unit/test_job_contract.py tests/unit/test_models.py
tests/unit/test_read_database.py tests/unit/test_read_resilience.py
tests/unit/test_operations.py tests/unit/test_intent_dispositions.py -q`:
406passed in13.91s. This uses actual SQLite files/processes, interrupted migrations,
consistent backup/reopen and legacy stores, with no archive/host execution.

- Gate log `.scratch/dbj-001/package-gate-attempt-3.log` SHA256
  d261a1ab3731774605608543705d7c48bb66499a0047a0478f681c8aee661956.
- Focused log `.scratch/dbj-001/owned-attempt-4.log` SHA256
  dd15442c8941b05dbc4647be762ede716143dfbcdd988524e618e038f0638c65.
-995-input frozen manifest `.scratch/dbj-001/gate-inputs-attempt-3.json` SHA256
  36b356f7632e70cf70415af4c4119bac86ba70fa758d7251d5e29689bba350f5.
  Rehash finds only the documented ADR index row placement/numbering change;
  all production, tests, fixtures and other human contracts remain unchanged.
  Final locked documentation repeat and1306-local-link check pass, no missing
  paths; `git diff --check` passes. Agent status/evidence edits are excluded from
  the frozen source manifest and remain reviewed separately.
-20-human-page disposition inventory `.scratch/dbj-001/document-dispositions.json`
  SHA256 ab0b4257573121eaca082e72a8f85195dd05ce263389c0df185385b83a85f842.
  Two created references,18updated pages/ADRs, none retired. ADR168/INV025
  preserve legacy provenance and narrowly scope application-authority supersession.

The three gate attempts and all focused/lint/link/doc failures remain recorded.
Attempt1 failed static negative-test assignments; attempt2 was deliberately stopped
(exit130) to repair terminal legacy evidence; neither supplies passing acceptance.
Final independent read-only review found no remaining contract/model blocker.

No selectable runtime authority, configuration migration, executable SQL jobs,
worker protocol or replacement UI is claimed. Those remain ordered dependencies
in DBJ-002 onward. New pure types are not imported by runtime routes. Existing
receipt schemas, four SQLite migration texts, archive/consumer authority and14
MCP tools are unchanged. New SyncIntent has a deterministic versioned golden
fixture; no existing runtime format is written differently, so this package
introduces no previous-binary cutover drill. DBJ-007 owns that required authority
compatibility/restore drill before selection.

Next: load only DBJ-002 and its required context. Build versioned relational
product intent/policy separately from generation-scoped configured_intent, using
new migrations and preserving stage1 read ownership. Keep the initialized/missing
DB authority barrier explicit and prepare owned migration/backup fixtures before
changing runtime authority. Schedules remain disabled on migration; production
selection, deployment, host/security/NAS changes, real archive access, push/images
and schedule activation remain separately authorized actions. Stages3–5 stay draft.
