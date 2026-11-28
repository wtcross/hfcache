# STG-008: Close stage 3 and consolidate single-root guidance

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [STG-007](stg-007-target-safety-drills.md) |
| Owner | Stage 3 implementation |

## Outcome

Accept usable multi-target management and a clear operator handoff while preserving serialization.

## Required context

All STG tasks; stage acceptance; workflow/release policy; documentation-maintenance and strict gate.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Run the final strict web/build and two-target integration/functional acceptance against the final relevant tree.
2. Confirm every query, job, locator and recovery path has explicit target identity or an intentionally pinned legacy scope.
3. Review the human register-target -> add-entry -> sync -> consume -> disable journey; consolidate misleading single-root examples and repair inbound links/contract tests.
4. Record actual source/disposable-NFS results and separate production adoption holds. Do not mount new production exports or change NAS restrictions from the implementation session.
5. Complete the plan/task evidence, clear active selection and leave stage 4 draft. Preserve the global lock until stage 4 explicitly replaces it.

## Acceptance criteria

- Stage-3 acceptance has observed evidence and the ordinary destination workflow is complete.
- Human documentation clearly separates desired placement, existing copies and live storage health.
- No unsupported concurrent execution or deployment is introduced.
- Required source tests pass and environment-dependent holds are accurately recorded.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

INV-024 binds indexed reads to catalog identity, freshness and visibility.
INV-025 binds job actions and replay to controller, principal and original
key. INV-026 distinguishes saved placement, observed copies, storage health
and admitted execution. The selected release preserves the global archive
mutation lock, provider enrollment, credential and consumer boundaries. The
guide changes explain existing contracts and require no new decision,
format or invariant. [Invariant register](../../../invariants.md) and
[ADR register](../../../adr/README.md).

## Documentation in this work package

The [Storage targets](../../../storage-targets.md) guide takes an operator
from an approved existing export and expected UUID through Register,
Test/Adopt, saving a desired destination, Sync, locating and copying an
immutable publication, then draining and disabling the target. Historical
copies retain their own locators. The site provisions its read-only exports.

| Human pages | Disposition |
| --- | --- |
| README | Retain the overview link integrated in STG-007. |
| Storage targets and Web UI Library | Consolidate the destination workflow, actual UI controls, observed copies and health. |
| Consumers | Update verified copy from an exact qualified manifest and UUID-matched published mount. Retain the single-root example. |
| REST API, API client, CLI and jobs | Update capability discovery, target-qualified reads, v3 job receipts/actions, and original-format v2 job commands. |
| Quickstart | Retain ordinary single-target setup and original UUID. Link the qualified reader and Jobs journeys. |
| Database operations and schemas | Clarify the stopped schema-18 upgrade, rollback and original-only catalog compatibility. |
| Native/rootless enrollment, recovery, operations, storage requirements and examples | Retain their distinct provisioning and recovery instructions, independent copy helper and historic references. |

The predecessor inventory reviewed 242 human pages and identified 11 journey
pages. This commit consolidates the ten remaining pages. The final detached
walkthrough inventories the selected tree, checks inbound links, anchors,
examples and capability-gated commands, and records each individual
disposition under `.scratch/stg-008-closure-assembly/journey-final/`. The
selected-tree document checks and their exact commands are in
`.scratch/stg-008-closure-assembly/focus-docs-final/receipt.json`.
[Documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md).

## Validation

| Layer | Outcome and evidence |
| --- | --- |
| Unit and integration | Four pytest groups passed across 18 modules, with 62 read lifecycle/transport, 104 target/job, 101 worker/recovery/provider and 50 migration/restore tests. All 317 passed. The executable, argv, JUnit and source checks are in `.scratch/stg-008-closure-assembly/focus-offline-01/receipt.json` (SHA-256 `80619d8f290d4b857097e1443ee54d39248039224d8cfc5ed138048d30918c9f`). |
| Installed native | The selected 0.3.13 wheel and browser completed the two-target journey, lost-reply recovery, independent physical checks and ordinary drain. `.scratch/stg-008-native-final/native-installed-76d32e986cb0/commands/` contains the actual argv and logs. `.scratch/stg-008-native-final/native-terminal.md` joins the protected receipts (SHA-256 `c0c0689658ffd93b509b6ed7406d5c45a4b0d80ef1f661a9a08214896157a465`). |
| Installed reader | Four immutable native cuts and the saved original packet passed. `.scratch/s8-reader/final-selected-wheel-acceptance.md` records the exact invocations, observed frames, five final-case locators and failed attempts (SHA-256 `1eae1bd8e12b00d59a8bb77db36cdd3a2e94ed7ad871abf8e8b0dc37cb21f1a4`). |
| Documentation and repository gate | Adoption requires the selected-tree guide walkthrough and documentation checks above, strict web/build success on the exact closure commit, and the comparison of its built wheel, sdist and UI with the selected release. The adoption record identifies the gate. The package comparison is retained beside it as `eight/package-comparison.json`. |

[Testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

## Execution notes and interruption handoff

The activation handoff below is retained from the accepted Stage 7 source, `4c73cd35`.

Activated after [STG-007](stg-007-target-safety-drills.md) in this local commit.
STG-006 at `8e5bbea6` records six successful installed jobs and four independently
verified copies on the two approved NFS targets. Use the final Stage 7 wheel and
matching browser to exercise qualified Cancel/Retry and original-key recovery,
then verify the retained model and dataset locators. Record the actual installed
outcome, ordinary drain, focused checks and documentation review before preparing
the final strict gate. Keep the global job lock and the reviewed stock rootless
profile intact.

### Selected product and installed evidence

Accepted STG-007 commit `4c73cd352c0cb77ee8eae7c72278a9fe08f45ad3`, tree
`5c3da35ebbaf786c5aa3dfedb8e886fdc1817764`, supplied the installed wheel
`6d596d92e766a2d73cc9cf4eb7e08ab8108a76aa76328d0fa6c076f742577e8d`
and UI manifest `d215e8d0d34a8b98a0d21b8fe563ccb4f53b1992d001cad7c8466f289a23ce10`.
The Stage 7 strict receipt `/var/local/s3g.s8lX9IEj/verified.json` (`54f7db55…`),
`.scratch/stg-008-closure-assembly/seven/adoption.json` (`21193670…`) and
`.scratch/stg-008-native-final/native-installed-76d32e986cb0/release-selection.json`
(`c9721f47…`) bind the sources, package, lock and browser.

On the two previously initialized disposable NFS children, the installed
browser and workers completed two model Plans and four model/dataset Syncs.
Four independent consumer copies and four private worker reports matched
both physical roots and manifest/payload digests. All earlier inventory
entries retained their digests and inodes. Fresh healthy generations were
original 5 and managed 9. The healthy browser, REST and protected SQLite
receipts are `7cce115e…`, `6a1101fb…` and `7fb44b7d…` in the native record.

The managed model deliberately failed after three attempts. While a second
managed dataset Sync held the original global mutation lock, the browser
retried the failed job and cancelled its queued child. Each committed POST
reply was deliberately dropped and recovered by one GET with its original
key. The SQL join bound source `61b03c632e0a4efa968574139d6f4e0a` to child
`69bc58f50be24471bac14f5be17f9f58` and cancellation
`c23d2ba4a7e247c197cd57deae42633f`. The child had zero attempts. The held
dataset published `ddb138e9b90b4b0d85ce326726514650`. The browser, protected
SQL/physical join and nine-job/two-action backup are `8884f486…`, `2182af85…`
and `249d72e4…` in the native record. The initial action observer refused
before submission and the corrected observer used the prior adopted target.
The record also preserves the proxy-pin correction, managed Realize stopped-ack
wait, relative export-path refusal and corrected diagnostic query.

After ordinary managed unmount, the native REST/browser cut showed original
generation 13 current and complete and managed generation 17 stale. The
original answered missing cross-target publications with 404/HFAPI007. The
stale managed catalog answered 503/HFAPI009. The live browser, REST and
protected outage SQLite receipts are `b9d821ee…`, `9427da07…` and `eba2e2f2…`.
All nine jobs reached terminal state (seven succeeded, one deliberate failure,
one cancelled). All three provider operations stopped, both test mount views
disappeared and seven enrollment locks were released. Six serving units and
the Hub stopped. The kernel check found zero case listeners across 20 visible
network namespaces and enforcing SELinux. Both protected original mount rows,
including mount 850 and `/srv/hfcache`, matched before, during and after.
The designated non-serving custody reservations remained in place.

### Independent readers and historical limits

The installed reader served authenticated REST and MCP on private Unix
sockets and exercised the actual CLI. Healthy/outage cuts for original
case `a5c4242cde92` each returned six qualified revisions versus four on the
original-only CLI. Fresh case `76d32e986cb0` returned ten versus six when
healthy and eleven versus six after withdrawal. The fresh healthy cut
invoked all fourteen MCP tools in 28 calls, including the expected
404/HFARG004 for a verification-only lookup of a Sync report. The three
other cuts each negotiated fourteen and invoked five distinct tools. The
four primary locators and the additional held dataset matched, the failed
model had no publication and the source SQLite identities remained intact.
All four aged offline cuts reported incomplete coverage and refused
cross-target misses with HFAPI009. The reader record preserves the first
offline resolver-metadata failure and the initial wrong verification-only
problem-code assertion alongside the corrected actual runs.

The same wheel parsed 695 saved original REST responses (165 current, 265
retained and 265 manifests), covering 165 model repositories, 265 publications
and 11,964 manifest entries. The packet contained zero datasets. Replay read
zero production payload bytes. Its semantic digest matched the historical
reader. The separate stock 0.3.12 physical sample covered eight files and
1,030,096 bytes from `Cudecnik/Qwen3.8-Flash-Next-refusal-projection`.
`.scratch/s8-reader/install-FGzRT20U/saved-production-reader.json` (`f5f2482e…`)
and `.scratch/stg-003/stock-0312-delivery-MWD55zJ4/sampled-model-installed.json`
(`dc4ba95b…`) identify these distinct observations.

- [STG-004](stg-004-target-aware-execution.md) and [STG-005](stg-005-target-qualified-reads.md) retain stopped-attempt recovery, frozen target/SHA and controller-scoped locator evidence. [STG-006](stg-006-storage-ui.md) retains the prior installed case's six jobs, four copies and ordinary retirement. Its controller and publications retain their own identities.
- In the simultaneous fault drill, disposable NFS mounts 827 and 1000 remained resident. The wrong sentinel returned `HFMNT007` with zero write probes. During that operation an independent healthy-target GET returned HTTP 200/Ready and the saved Library version advanced from 1 to 2. Ordinary withdrawal and a later healthy validation followed. `.scratch/stg-003/native-healthy-read-0e52d6e8284a/live-acceptance.md` retains the requests and stopped receipts.
- [STG-007](stg-007-target-safety-drills.md) records the direct UID/GID 1000 capless NFS consumer syscall (server EROFS/30, mount 850 and name absent before/after) and the installed 0.3.12/schema-18 to 0.3.13/schema-19 migration/rollback on owned SQLite. Original identities survived, ordinary restore rejected the old preimage, and the old binary refused before SQL/archive access. Earlier schema-19 restore retained newer state for reconciliation with admissions held. Wrong-root, missing managed manifest and changed-manifest projection cases refused promotion.
- The representative Stage 7 workload used a blocked managed collector. The matched full run missed the original Files ratio (1.481). The predeclared 4,000-per-arm repeat measured 89.00/77.28 ms healthy/blocked (0.868). Its first 500-request block exceeded 100 ms on both arms. STG-007 retains every failed run and the qualified result.
- The 170-path `.scratch/stg-006-execution/singleton-audit-b84f04a6.md` inventory and `scope-audit-8e5bbea6.md`, `scope-audit-seven-n28.md` and `scope-audit-seven-detail-n28.md` under `.scratch/stg-008-closure-assembly/` trace explicit target/job/locator/generation or original-only compatibility through the selected product (wire source `5de7aabc…`). Saved placement does not retarget a job or its retry.

### Operator handoff

The last recorded stock production selection was 0.3.12/schema 18. Its
existing original enrollment and stock reader remain supported. A site
upgrade requires a stopped, drained owner, a complete committed database/WAL
backup and matched preimage/release, protected successor selection, site
marker/bootstrap verification and original stock re-enrollment. A stopped
schema-19 upgrade leaves target execution paused. Native validation and Sync
require separately enrolled provider and worker roles. The old binary refuses
the selected schema 19. [Stopped stock upgrade](../../../containers.md#stopped-selected-stock-upgrade)
and [stock enrollment](../../../stock-rootless-registration.md#enroll-and-observe).

Native host bindings, independent read-only consumer mounts and entitlements,
NAS changes, release/image publication, production migration and schedule
enablement remain operator actions requiring separate authorization. The
global archive mutation lock remains in force. Stages 4 and 5 remain draft.

## Completion evidence

The accepted local commit contains the completed Stage 3 plan, this task,
the operator guide changes and the cleared selector. Adoption requires
`rtk proxy scripts/check.sh --require-web --with-build` to pass on that exact
commit and tree, followed by verification of the retained package/UI comparison.
`.scratch/stg-008-closure-assembly/eight/adoption.json` and its referenced
strict receipt record the immutable commit/tree, commands, outputs and
terminal outcome. The member-by-member comparison is retained at
`.scratch/stg-008-closure-assembly/eight/package-comparison.json`.
The site rollout remains under its own controls.
