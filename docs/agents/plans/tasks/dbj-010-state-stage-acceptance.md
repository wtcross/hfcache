# DBJ-010: Close stage 2 and review obsolete documentation

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 2: Database-owned configuration and jobs](../2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Depends on | [DBJ-009](dbj-009-authoritative-state-adversarial.md) |
| Owner | Codex, authorized stage-2 closure |

## Outcome

Accept one database-owned control plane with a simpler user experience and a safe deployment handoff.

## Required context

All DBJ tasks; full stage acceptance; documentation-maintenance; current workflow/release and source gate requirements.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Re-run final strict web/build gate, migration/restore/retry and browser-no-storage journeys on the final relevant tree.
2. Review authority maps against all remaining routes, timers, helpers and old stores; no hidden dual-write or auto-fallback path may remain.
3. Perform the human navigation walkthrough for add/save/sync/observe/retry/backup/restore and inspect-legacy-history. Remove unnecessary pages/sections only after moving valid requirements and fixing links/tests.
4. Document source acceptance separately from site-specific cutover authorization and installed results. Preserve all old evidence needed for eventual operator migration.
5. Complete task/plan evidence, clear selector and leave stage 3 draft; do not deploy or enable schedules as a side effect.

## Acceptance criteria

- Stage-2 acceptance is fully evidenced and the normal UI no longer depends on original-job ceremony.
- Required source/owned tests pass; release/cutover holds are explicit, not reported as deployment success.
- Human guides have current canonical owners and do not depend on agent plans.
- The global archive lock, credentials and consumer safety constraints remain in place.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Finish consolidation/removal records, test examples and navigation. Retain agent history, ADR identity and necessary legacy recovery guidance. Add concise agent routing for implemented job/database areas only.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

The table records observed acceptance results against the procedures below. Exact
commands and immutable evidence are recorded in Completion evidence. Add test cases to
the existing appropriate suites when behavior changes.
Use real SQLite/process/storage boundaries where the procedure requires them; mocks
do not prove those properties. Full details are in the
[testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Required procedure | Result | Evidence |
| --- | --- | --- | --- |
| Unit | Rerun targeted tests affected by final contract/doc changes and ensure negative compatibility cases remain enforced. | passed | Original bounded repair: 119 passed in 87.08s (`24b2daed`). Corrected Source14 fixture: 67 passed in 51.78s (`afde4496`), including compatibility and unchanged short-deadline negatives. Initial style failures, full Gate15 setup error and first correction's path-validation failure are preserved. Style/types passed on the final test file; product wire definitions unchanged. |
| Integration | Run final one-owner, legacy import, backup/restore and closed-authority integration acceptance. | passed | Final Source14 Gate16 passed all 13,766 default cases, including mapped real SQLite/process/import/backup/fenced-restore/recovery suites. Separate actual accepted008 Source13 drill passed (`1ad73288`); Source14 runtime/driver bytes are identical. Gate15 remains failed history. |
| Functional | Run `scripts/check.sh --require-web --with-build` and required real-API operator/user journeys not covered by that gate. | passed | All five actual API families passed at root and prefix. Six normal/reopen/real-restore-held database UI profiles passed with storage getters and methods denied; CLI, fourteen read-only MCP tools, retry/cancellation/restart and closure proofs passed. Extra old-wheel drill passed. Source/owned fixtures only. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed | Postapply walkthrough: 21 pages, 446 local links, 24 shell syntax blocks and Save JSON passed; receipt `4e2226f0`. Nineteen human-page dispositions retained; six routing/profile updates, three contract clarifications, no retirements. Agent router updated separately. Final strict Gate16 passed; human documentation bytes are unchanged on Source14. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | Gate16 session45637 finished 2026-11-14 13:04:05 UTC: strict0 and actual outer0, all 28 phases. 13,766 backend / 16 build / 5,010 unique combined web / 16 built-browser cases passed; three locked wheel profiles and actual zoom passed. Source/support/adapter unchanged; reviewed final checker `2c024473` passed after fresh shutdown and Source14 proof. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated 2026-11-14 after completed DBJ009 local green commit
`cfba5bfbaf8507c95d1cebd90c39ea8f998ff6aa`, clean main. Stage2 alone remains
selected; stages3–5 draft. Read the actual task/parent plan after its dependency
completed; do not infer production authority from prior owned checks.

Scope: final one-owner route/timer/helper/store audit; task-oriented human walkthrough
for add/Save/Sync/observe/retry/backup/restore/legacy history; concise implemented
job/database agent routing; preserve all necessary legacy recovery/history/provenance.
Root is sole versioned writer. Read-only independent lanes audit authority and human
navigation. Mutable coordination/evidence lives under `.scratch/dbj-010/`.

DBJ009 actual Source12 strict script0 passed all28phases (13731backend/16build,
4624unit/5010combinedweb,16browser,5actualAPIfixtures including6storage-denied
DatabaseUI profiles,3wheelprofiles). Its disclosed owned build-path amendment and
outer99 remain preserved; exact independent amended proof f260f0cc and final audit
064641eb pass. All Source12 bytes staged exactly (16a94ce8) into cfba5bf. Task010
explicitly requires a final relevant-tree rerun; prepare a clean final wrapper with
backend inside repository `.scratch` and build smoke outside checkout from the start.
Any human/agent routing changes must precede a fresh frozen input set and full gate.

Review INV024/025 and ADR167–170 and the documentation policy progressively. No new
product behavior or architecture is intended by closure; record concrete findings and
reasoned retain/no-impact dispositions. Required unperformed checks stay blocked with
specific prerequisites; a prior gate is not a substitute for this task's required
final run. Source/owned fixtures only, no push/publication/deployment/production data,
NAS/mount/security changes, existing-archive initialization or live schedules.
Migrated schedules remain disabled pending separately authorized operator transition.

Historical activation next step (superseded by completion below): bounded authority/navigation audits; inventory actual owned capacity for a fresh
final run without discarding prior evidence; implement any justified documentation
routing corrections, run affected checks, freeze final tree and execute full strict
gate plus final integration/no-storage journeys. Accept/clear selection only after
actual required checks and local delivery complete.

## Completion evidence

Stage2 source/owned acceptance completed 2026-11-14, delivered in this local
commit. DBJ001–009 retain their accepted commits and task-owned evidence. Final
Source14 has 1,240 inputs on tested baseline `cfba5bf`, set SHA256
`0ceef679d8d98e5876528fe61f2116c802217f18c12bcb779aefc8c3d843b20b`,
manifest SHA256 `5f3dac414dfe02ea6e42fb7964c525a0c4fa3a850e2c4b5c19b7cad10fb415c7`.
Canonical agent records are excluded from this runtime identity; application,
tests, human guides and router inputs are included.

Actual `rtk proxy scripts/check.sh --require-web --with-build`, session45637,
ran from 12:02:39 to 13:04:05 UTC with strict0 and observed outer0. All 28 phases
passed: 13,766 backend cases / 52 expected opt-in deselections in 2,812.16s;
16 build cases / 13,802 deselections in 53.11s; 4,624 web-unit cases are a subset
of 5,010 unique combined web cases, counted once; 16 built-browser cases, actual
Library zoom, three locked wheel profiles and all five real-API families passed.
There were no failures, errors, skips, xfails or xpasses in required test selections.
Six root/prefix database UI profiles proved normal Save/Sync/Jobs, actual process
reopen and real fenced restore with both storage getters and methods denied.
Actual CLI, the fourteen-tool read-only MCP allowlist, frozen retry, cancellation,
restart and graceful closure checks passed. Real SQLite/process suites cover
one-owner/import/backup/restore/downgrade and publication/recovery boundaries.

Exact evidence under `.scratch/dbj010gate16/` and
`.scratch/dbj-010/post-gate16-acceptance-prep-1/`:

| Evidence | SHA256 |
| --- | --- |
| Actual gate result | `fa30aee8dc8b42c741256d52a66017564f8936118ecb2ef62fae73d261e0d8d0` |
| Complete gate log | `bf9dc8b1e1537b5c441a8336c3309a7ed39552f97e904132c71777bb9da287fd` |
| Identical before/after support | `bfcfff4b804fb5d8c7c41238dc4325bf78d5ea6248aa4f676a4364d8dc3c3469` |
| Immutable two-path adapter | `9bbf78605ca848aadf791c41ff1ade82697c71dbe35149eeb50e6d3973f950f6` |
| Actual outer-exit observation | `0f686c144d31044542c92f9da0a12ac1d5c3b06bbb8d3925f2d23b855d542db7` |
| Fresh final seven-scope stopped-owner proof | `c0b28958edb5a3c7c9e7a7d3c9671aac24af6c81414eb3039765651575c4b30c` |
| Fresh full Source14 inventory/bytes/modes/kinds and retained Source9 controls | `273067ecf375bfe92c5afbf1a9428831257ea643e5f60fb688c5e8dc4dcde8a8` |
| Final observed-completion receipt | `af6bc4e2f1d3b495e214513e66e7c8f034f236e7c1a68bcfa849f30102f00ea1` |
| Reviewed final acceptance checker result | `2c024473202603950f204441d674dec3bb1b182bc8a89d5231e33214e1d32fad` |

Checker `3200cb42` and fixed post-exit collector received full Root and independent
static review. Three initial post-exit collector attempts failed closed on a new
current-user SSH session's cwd permission denial; all failed receipts remain.
Read-only metadata established exact `sshd-session` identity, root-owned SSH parent,
one validated session-title argument and no fixture arguments (`2bdd9a1c`).
Independent review approved adding only that pinned identity to the existing four
protected-host identities; the unchanged guard rechecks UID/starttime/comm/argv
hash/cgroup and rejects any fixture argument. Collector4 `6cffd38c` then exited0,
proving all seven actual scopes drained, retained unit MainPID0/no cgroup and both
current Source14 inventories exact. No process was signaled or security changed.
The failed checks and Gate15 retain their original outcomes.

The extra actual accepted008-wheel drill passed on Source13 (`1ad73288`), whose
runtime and driver bytes are identical to Source14. Retained Source10 million-read
measurements preserve their original attribution and explicit no-impact comparison
(`6d7aac48`); final gate pressure tests were rerun. Human walkthrough `4e2226f0`
passed 21 pages, 446 links, 24 shell syntax blocks and Save JSON. Nineteen human
page dispositions plus the contract addendum are retained (`b6d40118`); no page or
valid legacy recovery requirement was retired. AUTH001 enforces existing INV025
and clarifies ADR168; no schema, dependency or new architectural decision changed.

The exact focused and extra commands below are transcribed from their actual
launch receipts, not newly executed during closure. The 119-case batch passed in
87.08s and the corrected 67-case batch in 51.78s. The first correction's strict
path-validation failure, original RED and all style/retention/gate failures remain
in the history below. Receipt paths retain full argv, cwd, timing and log hashes.


```bash
rtk proxy /home/tyler/Projects/hfcache/.venv/bin/python -B -m pytest -q tests/unit/test_authority_compatibility_api.py tests/unit/test_host_authorization.py tests/unit/test_api_intents.py tests/unit/test_host_fixed_routes.py tests/unit/test_api_commands.py tests/unit/test_api_managed_configuration.py::test_configuration_read_and_empty_scope_preview_never_install tests/unit/test_api_configuration_applications.py::test_apply_requires_exact_preview_and_duplicate_never_reprepares_changed_base tests/unit/test_durable_jobs_api.py::test_guarded_sync_actual_tcp_conflict_and_same_key_observation tests/unit/test_durable_jobs_api.py::test_actual_tcp_fresh_client_and_reopened_database_keep_the_original_job tests/unit/test_durable_jobs_api.py::test_actual_tcp_basic_and_bearer_keys_are_scoped_while_reader_ids_remain_visible tests/unit/test_library_api.py::test_real_tcp_save_conflict_disable_fresh_session_and_interchange tests/unit/test_durable_job_actions_api.py::test_tcp_action_authorization_and_closed_body_precede_sql_changes --basetemp /home/tyler/Projects/hfcache/.scratch/a10g1
```

```bash
rtk proxy /home/tyler/Projects/hfcache/.venv/bin/python -B -m pytest -q tests/unit/test_authority_compatibility_api.py tests/unit/test_server_config.py::test_defaults_are_private_immutable_and_separate_from_archive_policy tests/unit/test_read_database.py::test_read_index_settings_are_strict_and_explicit tests/unit/test_read_database.py::test_sql_progress_cancellation_does_not_poison_later_reads tests/unit/test_read_database.py::test_reader_deadline_applies_even_when_next_statement_is_short tests/unit/test_read_database_pool.py::test_each_lease_has_fresh_deadline_and_aggregate_counters tests/unit/test_reader_lifecycle.py::test_expired_budget_is_charged_before_any_visibility_install tests/unit/test_reader_lifecycle.py::test_install_time_consumes_original_deadline_before_native_query --basetemp /home/tyler/Projects/hfcache/.scratch/q14b
```

```bash
rtk proxy env -u PYTHONPATH -u PYTEST_ADDOPTS /tmp/d9df/r/.venv/bin/python -B -m tests.fixtures.authority_compatibility_process drill --workspace /tmp/d9df/r/.scratch/c13 --wheel /home/tyler/Projects/hfcache/.scratch/dbj-008/schema12-wheel-from-gate4/hfcache-0.3.4-py3-none-any.whl --wheel-sha256 4e4990bad73159c24dea264c59fbf21e184e84eb5450ca58a871e8163fd71a91
```

The old-wheel command ran in `/tmp/d9df/r`; the focused batches ran in Root.
Final acceptance additionally ran the immutable checker with
`--completion-sha af6bc4e2f1d3b495e214513e66e7c8f034f236e7c1a68bcfa849f30102f00ea1`.

Local delivery includes the reviewed Source14 change and canonical closure records.
The before-commit index proof must match all 1,240 Source14 inputs; its observed
receipt and actual commit SHA are retained in `.scratch/dbj-010/current-handoff.json`.
The selector is cleared and execution stops; stages3–5 remain draft. Installed
rollout, publication, production-data access, live/NFS/mount/security changes,
existing-archive initialization and schedule activation remain separately authorized
operator actions under the runbooks linked below. Migrated schedules stay disabled.

The following execution history is retained chronologically; earlier pending/next
statements describe their original time and are superseded by this completion.

Authorityaudit732979b8 identifiesDBJ010-AUTH-001: selectedlegacyBasic commandauthorize_request errorcatchcanappendnewrefusedintentbeforeadmit_command selectedguard. RootactualownedASGI/realSQLiteRED19407exit1:1FAILED(Basicfrozenlegacyhistorychanged)/1PASSED(Bearerunchanged),7.84s; logSHA74d6be7e/sourcecfba5bf c7c586Source12. Repro/result under`.scratch/dbj-010/selected-legacy-refusal-red-1.*`; no Sourceedit/productioneffect. Fixmustpreserveexactoriginal/dispositionobservations andrefusenewlegacykeysbeforehelper/refusalrecord, enforcingexistingINV025/ADR168readonlyhistory. Clarifycontractbeforeboundedcode/regression; runfinalstrictgateafterfix. Source12currentlyunchangedforcapacityguards; no acceptanceclaim.

Capacityretentionamendmentproposedbeforeaction: prior009conservativeallrawtestinodespolicy isexecutionpolicy, whileuserrequiresvalidlegacyrequirements/history/provenance. Root+PKreviewaccept ONLYsuccessfulGate14fixturepayload compaction via<=64MiBprivategzip/PAXbatches, exactfileSHA+originalmetadata/xattrevidence, fsync/archive-streamverify/fullbatchdata-onlyrestoredrill beforeANYoriginalunlink. Preservealloriginallocks/barriers/credentials/controlfiles+dirs in-place; failedgates/rawbenchmarks/actualold008/source/5actualAPIfixtures/logs/currentwheelcopiesuntouched. Restoredinode/ctimedifferandmustnotbeclaimedunchanged. Concreteinventory/procedure+independentreview/currentstop+originalownerlocks+capacityproof stillrequired; NOarchive/cleanupactionyet. NoSQL/appopen/chcon/ACLchanges. Gate14wheel/sdistimmutablecopies retained `.scratch/dbj-009/accepted-source12-artifacts-1/` withhashprovenance beforefuturebuild.

Firstexplainedretentionaction actual56877 exit0PASS: qualifiedcode7f81004d/plan57e8bf16+independentpeerack, exactsuccessfulg14-native-00 measured-bytes65,536,000B. Privategzip/PAXmetadata+payload archived/fsynced, bothmembers/fullgzipCRC verified, independentfullrestoredcopySHA/mode/nsmtime/UID/GID/defaultxattrs equalsoriginal, originalfullSHA+metadata/source/currentstop/ownerlock rechecked, durableverification+intentbeforeexactunlink. Rawarchive SHA 2810914b49e66d8acbfec9f1464f95ce115c0adeac7e13b044ae819816aa6305 (159824 bytes), result1b861f14/Rootreview c1c7c3b3d17c1d1aa24832e186995244041d641f652f1fb2eb3f2c84c9efba88. Originalpayloadabsentexplicit; originalinodehistoricalevidenceonly, originalownerlock/WAL0/SHM/dirs/controls retained. Verifieddisposablerestorecopyremovedafterproof; noSQL/app/securitychanges. ObservedHomefree delta 65363968 bytes/mount-wide, nofullgatefitclaim. Allfailed/bench/old008/source/5APIevidenceuntouched. Source12stillfrozen; nextremainingboundedcapacitybatches.

The remaining twelve successful Gate14 native payload archives also completed:
all twelve subprocesses exited 0 using code `66e83b66`, independently reviewed in
receipt `ee8b0440`. Exact sizes were corrected before execution: native-08 is
32,768 bytes, native-09 is 3,276,800 bytes, and the other eleven are 65,536,000
bytes. The earlier plan prose is retained with its correction; no code change was
needed. The thirteen archives preserve 724,205,568 logical payload bytes in
1,767,779 archive bytes. Root rechecked all thirteen archive SHA256s, result
identities, absent originals, retained original owner locks/sidecars and matching
before/after Source12 and runtime bindings. Rollup receipt:
`.scratch/dbj-010/gate14-native-archive-all13-Root-review-1.json`, SHA256
`f247cbf7d8f7bdc8096f56ebf7b9f5748b20d16382d4f818e0818f16ee7b5306`.
Current Home free space measured 1,023,946,752 bytes. Per-action free-space samples
include delayed deallocation and are not summed into a capacity claim. Further
owned fixture capacity is required before the final gate. This is preservation of
verified logical payload and original metadata; original payload inode/ctime are
historical evidence, not reconstructed identities. All excluded evidence remains
untouched. Source12 capacity actions are finished; the reviewed authority repair
and human routing can now proceed before a single final Source13 freeze.

AUTH-001 repair is applied contract-first to API/jobs/decision168, then runtime and
regressions. The fresh legacy selected-authority guard runs after original
admission/disposition lookup and outside the authorization error catch, so rejection
cannot append refusal history. Original duplicate/conflict and legacy/body=None
semantics are preserved. No schema, dependency, new invariant or architectural
choice was introduced; this enforces INV025 and clarifies ADR168. Independent actual
helper/AST review `94e5bfee` passed. Initial Ruff format and two lint findings were
recorded in `initial-source-qualification-1.json` (`077ed04e`), then corrected with
the formatter, tuple parameter names and a typed private guard helper. Final format,
lint and Pyrefly checks passed; exporter and all 282 generated wire definitions
matched without regeneration. The real selected-SQLite/API regression batch passed
119 tests in 87.08s, including 30 fresh command/auth combinations and two original
duplicate/conflict cases. Its exact command, log hash and exit0 are retained in
`selected-legacy-refusal-targeted-green-1.json` (`24b2daed`). The original RED failure
and all attempted checks remain preserved.

Human navigation now exposes normal Save/Sync/Jobs/reconnect and qualified
database backup/restore before legacy original-handle procedures. Configuration
qualifies TOML as legacy policy; stale "not yet selectable" claims are corrected.
No human page or valid legacy recovery requirement was removed. Quickstart says
"For a legacy server" because that profile does not require SQL selection. Actual
postapply local link/heading, shell-syntax and Save-JSON checks passed (`4e2226f0`);
these are source/example checks, not execution of operator commands or network URLs.

Final Source13 frozen on both Root and the owned mirror: 1,240 rows, set SHA256
`a9e9cbd575768ccd603b1895775bb2c03796a156df2d0fa6a2ff4c897abf6281`.
Manifest `.scratch/dbj-010/final-gate15-prep-1/source13-inputs.json` SHA256
`4c8b6e69dce5a9c2f895e6cbdd25d7b88d088312470e24a22d29a26d71997a09`;
frozen tar `2186973458ca4bf6cd1289e22143572f5d4a2aef12f7d6dd97bfc46f7f368757`;
freeze receipt `b7bba58a`. Exactly twelve runtime/test/human/router paths differ
from Source12; canonical agent records are excluded from runtime identity only.
Mirror Git was aligned to authentic local `cfba5bf` with local object fetch,
compare-and-swap HEAD and index read-tree without worktree update. Original index
and changed Source12 file preimages are retained. Only the twelve reviewed paths
were copied; both inventories and full rows then matched exactly. No remote push,
deployment or historical evidence rewrite occurred. Final strict Gate15 is still
unperformed pending additional verified owned fixture capacity and frozen support
preflight; stage2 remains active and unaccepted.

Capacity inventory found 19,269 eligible successful Gate14 generic payload files,
1,777,142,817 logical bytes and 1,819,766,784 allocated reference bytes. These plus
current free space are insufficient for the final gate. Before any action Root
extends the retention policy to allow opaque payload bytes from the completed,
successful fullscale10 benchmark corpora, including main/WAL families, under the
same lossless archive and full data-only restore requirement. Preserve raw results,
reports, logs, manifests, source, original owner locks/control files and ancestor
directories. Preserve failed gates, the actual old-binary drill and all API/UI
evidence. No SQL/app open or checkpoint is permitted. Every family component must
be durably archived and fully restore-verified before any original is unlinked;
large files use bounded archive chunks. Original metadata/SHA/xattrs remain evidence,
while original payload inode/ctime cannot be recreated. Concrete peer-reviewed
procedure, current stopped-owner/source proofs and original locks remain required;
this paragraph records a policy amendment, not an executed retention action.

Correction before any corpus action: the cited 450,035,712/736,702,464-byte main
files and nonzero WALs belong to older Home-owned `benchmark-baseline-4` and
`benchmark-pressure-1`, not the accepted fullscale10 pair. Root conflated the
metadata identities; no payload action occurred under that mistaken description.
The accepted fullscale10 corpora are on `/tmp` and remain untouched. The exact
old Home families are in
`.scratch/dbj-009/final-gate-capacity-metadata-1/benchmark-corpus-and-nonzero-WAL-metadata-1.json`
(`9bf85149`). Root now explicitly permits lossless opaque archival of only those
two disposable corpus families, with the same complete-family verification before
any original unlink. Raw reports, failed-attempt evidence, logs, manifests, source,
original owner locks, controls and ancestor directories remain in place; failure
history is preserved, not discarded or relabelled. Main/WAL/SHM bytes and original
metadata/SHA/xattrs must all remain recoverable. No SQL open, replay, checkpoint or
application recovery is authorized by this retention operation. This correction
supersedes the mistaken successful-fullscale10 scope above before implementation;
concrete preparation and independent review remain prerequisites.

Final Source13 actual accepted-DBJ008-wheel drill passed, session70690 exit0 in
69.54s. Exact command is in `accepted008-source13-launch-1.json`; it runs
`tests.fixtures.authority_compatibility_process drill` from the owned mirror with
fresh `.scratch/c13`, using actual wheel SHA256
`4e4990bad73159c24dea264c59fbf21e184e84eb5450ca58a871e8163fd71a91`.
Both root and `/management` journeys preserve exact originals and uncertain
history, refuse three legacy POSTs, accept an explicit v2 intention and keep
schedules disabled. Old startup shims refuse with HFAPI023, and selected/held
installers leave manager, target and marker unchanged. Each profile's seven
CLI/observer and three startup processes joined without forced cleanup; all twenty
original PIDs are now absent. API and database owners closed normally. Both final
Source13 copies remained byte-identical. Root review `1ad73288` and raw result
`0490faf4` retain these observed outcomes. This is owned compatibility validation,
not installed qualification. The historical actual-old-wheel results remain intact.

Final coverage review `6d7aac48` maps one-owner/import/backup/fenced-restore/retry
and no-storage journeys to the unchanged default native/process suites and five
strict real-API fixtures. Those final runs remain required. The manual old-wheel
drill above is the extra owned check outside the strict gate. All 202 runtime
inputs were compared to accepted Source10: only the legacy request authorization
module differs; indexed reads, benchmark/native pressure, SQL/CAS, worker, renderer
and parser paths are unchanged. The accepted million-read pair is retained with
this explicit no-impact binding; the final strict gate still reruns its current
pressure tests. No performance result is relabelled as a new Source13 measurement.

Installed rollout remains a separate operator action under
[database authority](../../../database-authority.md),
[deployment](../../../deployment-centos-stream-10.md) and
[web migration/rollback](../../../web-ui/migration-and-rollback.md). Source
acceptance does not authorize publication, installation, production-data access,
archive initialization, host/NAS/mount/security changes or timer activation. An
authorized operator must qualify the actual installed profile and protected
bootstrap/credential/host bindings, prove old executors and observers stopped,
retain original locks and recovery stores, perform protected drain/import/backup/
verify/select under the runbook, verify owned graph and consumer reads, and keep
restore/downgrade barriers enforced. Migrated application schedules stay disabled
until a separately authorized transition proves the old scheduling authority is
disabled. Local source tests and fixtures do not report any of those site actions
as completed. Stages3–5 remain draft throughout this closure.

First non-database fixture payload archive completed, session19420 exit0. One
14,434,376-byte retired `.b14` package binary is preserved in a 4,601,141-byte
private archive (`9d968b8d`), with metadata/xattrs, full CRC/member verification,
complete restored-copy hash/mode/time/owner/default-xattr equality and fresh source
hash before unlink. Original fixture environment and source lock files remain;
their advisory flocks supplement current process-stop evidence rather than prove
application-owner termination. Current Source13 and historical successful Gate14
Source12 provenance remain distinct. Source/runtime/current-stop and close checks
passed. Result `.scratch/gate14-first-code-archive-1/result.json`, SHA256
`36ca167b1e36d875d2cfbaa4feebfaa429e5507d038c5e1bbd86b3b3f6536e2f`;
Root preexecution review `08707841`. This first bounded batch does not establish
enough capacity for the final gate; larger qualified batches remain pending.

Both exact old Home corpus family archives completed with exit0: baseline4
session22276 result `0215b12f`, then pressure1 session79518 result `b89936b2`.
Code `15add1c9`/context `f2787cbf`/inputs `5580e869`/plan `49117991` received
Root full-read and independent full static review before execution. All four
components of each family were durably archived and independently restored and
verified before either original main/WAL unlink. Twenty-six bounded archives
preserve 1,314,876,560 complete-family bytes in 93,855,145 archive bytes. Original
SHM and owner-lock files remain with exact metadata; original DB/WAL identities
are historical, their bytes/metadata/xattrs fully recoverable. Root rechecked
archive hashes, all raw retained controls, source/runtime/current-stop and close
results. Raw reports/failure history/logs/manifests/source, accepted fullscale10
corpora, failed gates, old-binary drills and API/UI evidence remain untouched.
No SQL/app open, replay or checkpoint occurred. Rollup
`.scratch/dbj-010/old-corpus-family-archive-prep-1/Root-both-families-postreview-1.json`
SHA256 `88d56940d062f3fc9a3de9af4aa6df8cd8c66e99ec9971a7520e47937130ed69`.
Actual Home free space measured 2,025,725,952 bytes after closure. Final gate still
requires additional space; the current source remains frozen and unaccepted.

Before further retention actions, the conservative non-DB fixture selection was
reduced to 426,355,614 bytes; the initial broad classification is not an execution
eligibility or capacity guarantee. Root permits lossless compaction of the
123,418,607-byte disposable classification inventory once all consumers have
extracted their pinned subsets. Runtime contexts do not read that raw inventory.
Retain its complete logical SHA/bytes/metadata in bounded gzip chunks, verify a
complete fresh restored copy and durable proof before replacing the raw record,
and record its archive location. This is evidence preservation, not removal of
history. The extracted execution manifests stay raw while pinned by actions.

If needed after those batches, Root also permits the same opaque archival of
qualified WAL0 test-database mains in the exact owned Gate12/Gate13 fixture roots,
using existing metadata and fresh current-stop proofs. Original owner locks,
WAL/SHM, controls and directories remain raw; all failed-run reports, logs,
source and provenance remain untouched. Every original database byte and metadata
must be archived and fully restore-verified before unlink. The earlier blanket
failed-fixture exclusion was a conservative execution policy; this bounded
amendment preserves the complete logical failed-attempt evidence and all original
controls, while treating only disposable payload inode/ctime as historical.
No SQL/app open or changed failure outcome is implied. Exact subset, safe scope
allowlist and independent code review are required before any such batch executes.

The raw classification inventory was losslessly compacted after both readers
confirmed all pinned subsets were extracted and no runtime context reads it.
Session55986 exit0 preserved its 123,418,607 bytes/SHA `d2544252` in two bounded
gzip chunks totaling 7,257,309 bytes. A complete independent restored copy matched
SHA/mode/nsmtime/owner/default xattrs before exact raw unlink; metadata, durable
proof and intent remain. Result `6092c8da` under
`.scratch/dbj-010/classification-metadata-archive-1/`. The original raw path is
explicitly absent; full logical evidence is recoverable from that archive.

Multi-file retention preparation found and corrected two static constraints:
enforce the fully consumed uncompressed gzip size as well as compressed size;
allow retired standalone non-DB files without inventing associated locks, while
every database still requires its true original owner lock. Root's actual
17,355-file metadata preflight (`5fec57b0`) then refused four intentionally unsafe
fixture ancestors. Exactly thirteen descendant payloads (165,395 bytes) were
excluded; their originals remain raw. No ancestry check or permissions were
weakened. The corrected 17,342-file manifest passed all metadata/7,440-parent and
descriptor-budget checks (`dcbb234b`). Existing controls are retained, and current
process-stop proof is mandatory even where no fixture-associated lock exists.

Actual G14 database retention session36369 passed batches0–5, then stopped at
batch6 with `INCOMPLETE`, exit1. Root's serial procedure did not continue. Failed
batch result `85dfdd79` records zero original unlinks and clean descriptor closure;
every original, partial restore and archive remains. Read-only diagnosis
`7cfe3194` proved source, archive and restored bytes had identical SHA `955edfde`;
only the existing SELinux label differed from a fresh restore's default label.
No label/ACL/security setting was changed and the equality check remains intact.
The run receipt `88958cf2` preserves all six prior successful results and the
failed attempt, rather than reporting the whole fifteen-batch run as passed.

Read-only metadata/xattr survey `ec58e359` found six such mains among the 497
remaining G14 databases; those six stay raw. The other 491 mains (537,313,327
bytes) may be scheduled in a fresh reviewed manifest/output, preserving the failed
batch rather than automatically retrying it. All 17,342 non-DB payloads and all
718 qualified G12/G13 mains matched the fresh restore defaults. The latter also
passed current main/owner-lock/WAL0/SHM and 1,518-parent metadata checks (`076b7fca`),
with 793,387,102 logical payload bytes and no physical-free-space guarantee.
Non-DB serial session93500 is now running the reviewed corrected batches; its
actual final result remains pending. Source13 is unchanged, final strict gate
still unperformed, and stage2 remains unaccepted.

All 21 non-DB batches completed with exit0 and Root postchecks (`66d18bb2`). The
fresh remaining-G14 cohort then passed all nine batches (`1ab02855`), and the
explicit G12/G13 cohort passed all thirteen (`d2667d81`). The six incompatible
labelled mains and the failed batch's raw artifacts remain. Complete archives,
full independent restores, retained original owner/sidecar/control identities,
current-stop/source/runtime checks and close results were verified before each
next batch. Combined run receipt `47bcf5e3` truthfully records that 3,664,363,520
bytes free was still below the gate's preparation target; logical bytes were not
reported as physical capacity.

Before the final small capacity action, Root permits lossless gzip compaction of
only the inactive Source1–Source6 tar snapshots under `.scratch/dbj-009/`.
Their complete tar bytes, original SHA/metadata and provenance remain recoverable;
each fresh restored tar must match the original fully before its raw tar is
replaced by a bounded gzip archive and durable proof. Working source, current and
accepted Source9–Source13 artifacts, all raw run/failure reports, controls and
execution manifests remain untouched. This changes storage of historical source
snapshots, not their content or attribution. Final gate support has no dependency
on those six raw paths. Record exact actions and archive locations; stop on any
failure and preserve partials. This bounded evidence-preservation action does not
authorize deleting history or claim the old physical inode/ctime can be recreated.

Inactive Source1–Source6 snapshot compaction completed, session77370 exit0:
135,188,480 complete tar bytes preserved in 28,846,852 gzip bytes, with each full
independent restored tar SHA/mode/nsmtime/owner/default-xattr verified before raw
unlink. Original tar identities/SHAs, archive hashes and durable proofs/intent are
retained in `.scratch/dbj-010/inactive-source-tars-archive-1/`; result SHA256
`e82c1ab65d020c463e589373651a2e3bcc61dd32bd21e466bd9f4a878b16db7a`.
Working source, Source9–Source13 artifacts and raw reports/controls/manifests stayed
unchanged. Home free space measured 3,770,535,936 bytes after closure.

Actual final pre-gate scoped drain/source/runtime proof passed (`7b2dbd05`): no
owned prior fixture processes, unit owners or cgroups remain active. Source13
and retained Source9 controls are independently bound. Actual final support
preflight session9413 exited0 (`8418e15c`): both Git heads and all 1,240 source
rows match, own locked 90-package environment/tools/browser bindings pass, and
Home free space 3,770,372,096 bytes exceeds the declared floor. Root then launched
the already reviewed frozen Gate15 runner in session26777. The unchanged strict
command started 2026-11-14 10:31:15 UTC on Source13 `a9e9cbd5`, with backend
`.scratch/g15/p1` and outside-checkout build `/home/tyler/.b15/p2` configured
before either phase. The immutable adapter and final source/support equality
remain required at completion. No further heavy fixture/archive/provisioning or
source/mirror changes run alongside the gate. Mutable, read-only progress samples
are retained in `.scratch/dbj-010/strict-gate15-monitor.jsonl`. Gate completion,
all required journey results, final owner drain, local delivery and selector
clearing are still pending; stage2 remains active and unaccepted.

At 11:12 UTC the read-only monitor was corrected to include wrapped pytest
continuation lines. Its earlier filter had missed one `E` at 6% in
`test_authority_compatibility_api.py`; earlier "no reported failures" progress
messages were incomplete monitoring, not acceptance. The corrected monitor
preserves that error while the backend continues toward completion. Static case
ordering suggests the final Basic-password suffix case, but the actual traceback
must determine the cause. The focused 119-test pass remains valid evidence and
does not override the full-run error. Do not weaken production guards or invent
an explanation. Let the backend finish for complete diagnostics, preserve all
attempt artifacts, then make the bounded correction and rerun required checks on
the final relevant tree. No source/runner/support change is made during this run.
Stage2 remains active and unaccepted.

Gate15 completed with outer1/script1: 13,765 backend tests passed, 52 expected
opt-in tests deselected, and one setup error in 2,857.55s. The exact case was
`test_loaded_basic_password_cannot_double_as_worker_key[\r\n]`. Its `selected`
fixture reached import begin/status/storage accounting, where the existing
cumulative 1,000ms read-snapshot deadline raised HFAPI005. The test body did not
run. The historical timing cause is unknown; no GC/slow-SQL explanation is
claimed. Source13, support and immutable adapter were unchanged. Later web/build
phases were not run. Raw log SHA `49e5e5ab`, result `3754da4a`, Root failed-run
receipt `1c41e540` and fresh stopped-owner/source proof `f41f183d` are preserved.

The bounded correction changes only this fixture's closed administrative import
setup to the existing supported 10,000ms budget. Its returned API independently
retains the default 1,000ms settings; production, worker, performance and all
deadline/row/byte guards are unchanged. No public contract, schema or ADR change
is needed. The first correction's Python-mode model dump failed strict path
revalidation (30 failed, 15 setup errors, 22 passed); log `a1490a27` and the draft
remain. JSON-mode serialization corrected that round trip without bypassing
validation. Actual rerun session72119 passed all 67 cases in 51.78s, including
the 45 compatibility cases and existing default/configuration/short-deadline
negative checks. Style, format and full types passed. Independent correction
review `9177ed0e` records both the static miss and actual failure.

Source14 is frozen on both roots: 1,240 rows, set
`0ceef679d8d98e5876528fe61f2116c802217f18c12bcb779aefc8c3d843b20b`,
manifest `5f3dac41`, tar `8f85c9fc`, freeze receipt `f006827e`, focused receipt
`afde4496`. Exactly one test file differs from Source13; all runtime and human
documentation bytes remain identical. Gate16 preparation preserves the strict
command, original two pytest argument lists and correct fresh paths from the
start. It has not run; capacity and actual preflight remain prerequisites.

Before further capacity actions, Root permits lossless compaction of exactly nine
inactive completed typechecker-debug JSON records and four old Stage2 benchmark
JSON reports listed in `.scratch/dbj-010/closed-records-compaction-plan-1.json`.
Every logical byte, original SHA/metadata/xattrs and outcome attribution must be
preserved in bounded gzip chunks and verified by a complete independent restore
before raw unlink. Raw path absence and archive location must be explicit. This
amends the prior raw-report retention policy without removing logical history or
relabeling failed outcomes. Current execution manifests, source, controls,
credentials, candidate/backup files and the failed Gate15 case remain untouched.
These records are not inputs to current runtime guards or Gate16 support.
New G15 payload archival must exclude all `selected-api*` trees, including the
failed fixture; all current owners must be stopped and every retained interlock
and sidecar preserved. No security/label/SQL/mount/production change is authorized.

Closed-record compaction completed, session60086 exit0: all thirteen exact records
passed full independent restore/CRC/SHA/metadata/xattr checks before raw unlink.
Their complete 2,350,078,385 logical bytes are retained in 210,027,875 compressed
bytes with original metadata, attribution and archive locations. Result
`.scratch/dbj-010/closed-records-archive-1/result.json`, SHA `a081772d`.
Original statuses and failures are not parsed into new outcomes or relabelled.
No old eleven-database corpus or older NativePressure cohort was archived; their
read-only FIEMAP evidence remains a capacity reference, not a reclaim claim.

G15 metadata preflight (`b3f93dc0`) accepted all thirteen NativePressure payloads
and identified six incompatible security labels among 861 database mains. All
`selected-api*` trees and those six mains remain raw. Native session10413 passed
all thirteen serial actions and Root postchecks (`c3643f35`), preserving original
intent/index-owner locks. Database session83759 then passed only indices0–7,
with complete verified restores and original lock/WAL0/SHM preservation, and
stopped when sufficient capacity was reached (`512fca87`). Indices8–14 remain raw
and were not claimed as executed. Original controls, credentials, candidate and
backup files, failed-case data and logical history remain preserved. Source14
was unchanged throughout. Actual free space measured 3,779,006,464 bytes.

Fresh actual Source14/current-owner drain passed (`f15b9da4`) and actual Gate16
support preflight session47015 exited0 (`13628f2c`), verifying both 1,240-row source
copies, current HEAD, locked 90-package environment and exact tools/browser
bindings. Gate16 runner/support/preflight were fully reviewed and independently
accepted (`7bfb622b`). The strict command began 2026-11-14 12:02:39 UTC in actual
session45637, Source14 `0ceef679`, with backend `.scratch/g16/p1` and build
`/home/tyler/.b16/p2` fixed from the start. Actual outer launch uses the same
environment-unset/Python `-B` form as Gate15; advisory `-I -S` parent flags in the
prepared plan were not used. The strict child command and adapter behavior are
unchanged. Expected immutable adapter SHA is `9bbf7860`; initial support snapshot
is `bfcfff4b`. Full source/support equality, script0/outer0, every required phase,
fresh final drain and local delivery remain mandatory. The corrected monitor
includes both prefixed and wrapped pytest progress lines. Gate16 is running;
Stage2 is still unaccepted and later stages remain draft.
