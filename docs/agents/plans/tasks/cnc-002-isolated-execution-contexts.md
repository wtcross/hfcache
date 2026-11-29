# CNC-002: Remove shared mutable execution state

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 4: Controlled concurrency](../2026-11-10-plan-controlled-concurrency.md) |
| Depends on | [CNC-001](cnc-001-resource-conflict-contract.md) |
| Owner | Stage 4 serial execution isolation |

## Outcome

Make command workers safe to run independently before any real overlap is allowed.

## Required context

CNC-001 audit; stage-3 target context and stage-2 worker protocol; download producers, caches, progress callbacks and reporting state.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Move mutable per-run state, temporary names, caches and progress accounting into immutable-identity-bound job/item/attempt contexts.
2. Ensure download/hash workers cannot call publication or maintenance paths directly; route those effects through the target owner.
3. Retain unique staging/cache ownership and exact target/repository binding, including producer join/drain guarantees on failure and cancellation.
4. Remove hidden global-catalog read/merge/write assumptions or retain their explicit wider owner. Do not share non-thread-safe clients/connections across execution contexts.
5. Keep scheduler concurrency at one while refactoring and preserve existing outcome/report semantics.

## Acceptance criteria

- Parallel-capable contexts have no unowned shared mutable mutation state.
- A late progress callback cannot modify another attempt or a completed result.
- Staging/producers are attributable and joined before ownership is released.
- Serial behavior and existing archive-format guarantees remain unchanged.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

Reviewed AD-09, AD-17, AD-18, AD-19, TX-01/02/07, INV-007, INV-025 and
decisions 111, 115 and 184. Implemented the preparation and attempt boundaries
already selected in decision 184. Updated AD-19 and decision 111 for the
explicit preparation context. Current invariants cover duplicate journal
refusal, preparation rights, progress sealing and companion lifetime. The
archive format, controller SQL owner, global active slot and common archive
flock retain their previous contracts.

## Documentation in this work package

Update developer/architecture and worker troubleshooting references with actual ownership boundaries. Keep thread/process mechanics out of common Sync instructions.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

Updated `architecture.md`, `archive-ownership.md` and `invariants.md` for
preparation and effect scope. Updated `jobs.md` and `recovery.md` for joined
terminal reporting and interrupted transactions, and `development.md` for the
executable custody checks. Updated the ADR index and existing AD-19, decision
111 and decision 184. Retained the common Sync workflow, configuration, API
examples and storage contracts because preparation leaves those surfaces
intact. No human pages or examples were created, moved or removed.

## Validation

The checks below ran in owned local fixtures. CNC-006 and CNC-008 cover
disposable NFS behavior and the transition between execution modes. See the [testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Observed result |
| --- | --- |
| Unit | In-flight progress sealing, stale callbacks/reports, exact replay, and duplicate transaction refusal passed. |
| Integration | Strict and prefetched Sync denied publication, cache deletion and foreign journal/staging writes during preparation. Ingestion and Verify hashing denied archive effects and returned evidence to the owning command. Common-flock waiting and native target revalidation passed through actual descriptor and worker paths. The native target fixture uses synthetic mount information. |
| Functional | Owned SQLite/process cancellation observed the original producer TID and both kernel flocks, then verified joined drain, companion hold during acknowledgement and retained staging. Measured outcome/failure and interrupted prefetch fixtures also passed. |
| Documentation | The documentation checker passed 244 human documents and 44 helpers. Jobs, Recovery and Development link to the applicable ownership and validation details. Common Sync examples retain their existing commands and outcomes. |
| Repository gate | Independent `rtk proxy scripts/check.sh` passed on the repaired candidate. The default suite passed 19,320 tests with 52 deselections. Source and wheel builds and the three locked installation profiles passed. |

## Execution notes and interruption handoff

Implementation began on 2026-11-29 after CNC-001 commit `46a1e03`. The
attempt owns its transport, heartbeat, control/progress and target callback
state. Strict and prefetched transfer receive an explicit preparation grant.
Synchronous hashing retains read and measurement rights. The foreground
command retains effect ownership while SDK file workers run in fresh
contexts.

An earlier process selection containing `test_database_job_process.py`
passed 79 tests before the strict-transfer and hash scope refinements. The
first domain selection passed 156 tests and found one fixture expecting
its old writable context. An interim broader domain run passed 203 cases
and found a test-only polling keyword error. An interim broad process
rerun read a transitional import while subprocesses were starting during
edits. Those attempts are incomplete for the final candidate. The final
selections used frozen source.

## Completion evidence

The initial source/test patch against `46a1e03` hashes to
`bc7fdc78488d329d76530b725c064f4f5fc64bf0` when hashing the output of
`git diff --binary -- src tests`. Final local selections passed 10
domain and seven process/IPC cases on 2026-11-29. Ruff and type checking
passed. Two pending-frame retry cadence cases passed separately.

```sh
rtk proxy .venv/bin/python -m pytest -q --basetemp=/var/tmp/ci.rbIhBW \
  tests/unit/test_synchronize.py tests/unit/test_job_execution.py \
  -k 'prefetch_and_fresh or wait_for_the_original or interrupt_finishes or runner_drain or existing_journal_and or real_sync_pins or revision_verification_checkpoint'
rtk proxy .venv/bin/python -m pytest -q --basetemp=/var/tmp/ci.kRGpcA \
  tests/unit/test_job_worker.py tests/unit/test_job_ipc.py \
  tests/unit/test_job_worker_progress.py tests/unit/test_job_recovery.py \
  -k 'native_producer_revalidates or target_qualified_processes or retired_attempt or seal_joins or actual_cancel_joins_transfer or real_sql_worker_persists_measured'
rtk proxy .venv/bin/pyrefly check
rtk proxy .venv/bin/python scripts/check-docs.py
```

Independent review passed 51 cases in 39.07 seconds in the review
checkout. It covered IPC, borrowed/common locks, stale callbacks, both
preparation paths, independent lock waiting and interrupted producer join.

```sh
rtk proxy env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src:. \
  /var/local/c4.i2IkZE/sol/.venv/bin/python -m pytest -q --basetemp=/var/tmp/c4.i2IkZE/r2p \
  tests/unit/test_job_ipc.py tests/unit/test_borrowed_archive_lock.py \
  tests/unit/test_command_locking.py \
  tests/unit/test_job_worker_progress.py::test_seal_joins_inflight_progress_and_old_callbacks_cannot_change_next_attempt \
  tests/unit/test_synchronize.py::test_prefetch_and_fresh_sdk_thread_can_only_prepare_their_own_effects \
  tests/unit/test_synchronize.py::test_independent_command_can_wait_for_the_original_flock_during_prefetch \
  tests/unit/test_synchronize.py::test_an_interrupt_finishes_the_active_download_and_cancels_the_pending_queue
```

Independent frozen-candidate functional runs passed cancellation, heartbeat
loss and terminal acknowledgement recovery. Their source and exact procedure
are retained in `/var/tmp/c4.i2IkZE/cnc002-validation/c2/`. Both original
kernel locks stayed held through the actual producer join in each case.
Cancellation preserved staging and recorded no outcome. Heartbeat loss
preserved one pending frame across six attempts. Losing six authentic
terminal acknowledgements left exactly one successful SQL result.

The frozen review checkout's Git subtrees were
`9f24d5b61965aae54e9e88f3fe4ef602ab98c623` (source) and
`4e164034a4efdb17b6b17435b65c3cfd0760b436` (tests). From the external
`cnc002-validation` directory the functional command was:

```sh
rtk proxy /home/tyler/Projects/hfcache/.venv/bin/python -B check_candidate.py \
  --source /var/local/c4.i2IkZE/review2 --run c2 cancel heartbeat outcome
```

| Evidence | SHA-256 |
| --- | --- |
| `source.json` | `3a8eb7c1ba12dd92d7bb40ea7f248b1ef2a89fb12d836d99eea53ff4e30517e8` |
| `cancel/result.json` | `060022416ed7d634e49b7e949648154c7d3ce819419895e31de721eeab1475b1` |
| `heartbeat/result.json` | `50d375b1d03d45b246561ef4b08e059f13cab5392e6cbe00c09256eafc61d1b9` |
| `outcome/result.json` | `a0c827d4015bab04135624d7d354f05efc90d03891812d1c0f36b9b7d994a1bf` |

On the same candidate the mixed-maintenance fixture observed 24 refused
maintenance lock attempts during real transfer and process stop. After a
pidfd-directed kill and reap, the controller kept the unresolved Sync in
custody and rejected the queued verifier. A separate global-mode drain
refused after 5.008 seconds with both original flocks held and replied
`idle/draining` to a second writer. Its retry after producer join took 51 ms.
The queued job, original publication and lock inodes survived reopen. The
second job completed at epoch 2 under the same selected execution ID.
The receipts are `/var/tmp/c4.i2IkZE/mixed/results.json` and
`/var/tmp/c4.i2IkZE/drain/a2/result.json`.

Gate 5 on tree `aca1b6831b029b390fec760dbf503322beaae6a5` discovered a
stale whole-module source pin in the public wire exporter. The independent
reproduction failed at `test_config_wire.py::test_only_public_configuration_models_are_registered_and_no_private_candidate_is_exported`.
The original gate was stopped after this reproduction. Its failure receipt
and input manifest remain under `/var/tmp/c4.i2IkZE/5/`.

Review found five affected module pins in `wire_audit.py`. They cover
quarantine cleanup, recovery, repair, command services and verification.
The changes restrict execution ownership. The exported 338 public definitions,
167 routes and 219 semantic entries matched the predecessor after regeneration.
The JSON IR and generated TypeScript carry the new wire source digest
`c14f8230a2b682383aa467b4c2551207c0022412e55d6026a102aeda8d31945b`.
Updated the developer wire-regeneration guide to cover internal changes to
pinned modules. The independent exporter check and all seven configuration
wire tests passed after the repair.

The implementation worktree passed 236 Python regression cases, 4,967
frontend unit cases and the 5,367-case combined component and unit coverage
suite. Python and TypeScript generator drift checks, typecheck and strict
negative fixtures passed. A fresh pnpm 11.18.0 frozen offline install reused
348 packages, with zero downloads. The first combined Python run lacked the
fixture's `.scratch` parent and the first offline store lacked React. The
successful replay used the owned fixture directory and complete locked store.
The wire-only repair patch SHA-256 is
`c4fcd461942efb523e75935604930ef586170adb8daec7d84b65a6c73e000375`.
The exact commands below ran in `/var/local/c4.i2IkZE/sol`. Its
`.scratch/cnc002-wire-validation/` directory holds the logs.

```sh
rtk proxy .venv/bin/python scripts/export-web-contracts.py --check
rtk proxy pnpm --dir web run check:wire
rtk proxy .venv/bin/python -m pytest -q --basetemp=/var/tmp/cw.sIVT7L \
  tests/unit/test_config_wire.py tests/unit/test_job_wire.py \
  tests/unit/test_web_wire_corpus.py tests/unit/test_web_ui_assets.py \
  tests/unit/test_web_release.py
rtk proxy pnpm --dir web run test:unit
rtk proxy pnpm --dir web run typecheck
rtk proxy pnpm --dir web run test:strict-fixtures
rtk proxy pnpm --dir web run test:component
```

The next strict run on tree `60c7fdcab60349432790771cac9e3d2d87f08ea7`
passed lock, wire, formatting, lint, type and documentation checks. Its
backend run stopped after 12,244 passes, one failure and 52 deselections.
The two-target restore test persisted two attention decisions as expected
and then raised during target-pin release. The restore transition held its
original flock continuously. Its original logical borrow scope had ended
before SQLite commit and the final recheck. The gate result hashes to
`2fcb06e2d2e968900a352e2ef1ec9d70fbd6559a63f6ff3333ba240c35b83fe1`.

Restore now rechecks its exact original protected loan in each active
scope. Normal preparation checks expire with their initial borrow and
observational checks retain their read-only authority. The human contract
in `database-authority.md` describes the pin lifetime and the SQLite
commit boundary. The repair patch hashes to
`9572dd47b91918eaf6a35c4ac278ce8069cfa0143730e53748fc682491f0f729`.
Independent replay of the two-target case passed in 172.66 seconds. Four
incomplete reviews each held both jobs. The fifth review admitted both
and produced one completion. Twelve independent lock and worker controls
passed in 37.92 seconds. The original and repaired runs are preserved in
`/var/tmp/c4.i2IkZE/r6.qNdU5v/` and the original gate in
`/var/tmp/c4.i2IkZE/6/`.

Additional serialized controls are retained under `/var/tmp/c4.i2IkZE/`:

| Receipt | Observation |
| --- | --- |
| `sdk/reference.json` | Two real SDK Syncs transferred and published 12 files totaling 655,504 bytes. |
| `aliases/verified-s1.json` | Four requests in one repository resolved to A, A, B and A. Twelve payload transfers totaled 655,514 bytes. Both immutable publications survived; the two aliases reused the original matching publication. |
| `sdk-pressure/checked.json` | External allocation on a private 4 MiB filesystem refused one job before transfer. An underestimate caused an actual SDK write to return ENOSPC in a second run. The partial revision stayed unpublished and all six peer files retained their hashes. |
| `stale/r4/rechecked.json` | After proven death of the original worker a pinned retry succeeded. Two late messages were refused after replacement; all 114 SQL tables and the archive files remained identical across the late arrivals. |

The complete post-repair package gate ran on 2026-11-29 against tree
`76c979f262482a61f0beae2fdaa37180a341e561`. The controller verified all
2,161 input files after execution. Pytest passed 19,320 tests with 52
deselections in 6,777.68 seconds. The sdist, wheel and base, server and
server-plus-MCP installation checks passed. The gate and service both
exited zero. The gate receipt in `/var/tmp/c4.i2IkZE/7/result.json` has
SHA-256 `e3d3be2a51fd5533bdc1b58ea167b8257f03280fc20e5374b47ca0f7407be481`.
The check log has SHA-256
`dd0deb8da8835af42f1e1a84d85767b26c47a51f910fa153215ed7419c7c2ef5`.
The implementation and all product contracts in this commit match the
gated tree. The final agent record and selector incorporate the observed result.

Thirty-three further restore regression cases and eleven native controls
passed. The same-target and two-target serial controls each ran two Sync
and two Verify jobs through authenticated HTTPS and worker IPC. Each verifier
counted 8,388,672 bytes. The second received `busy` until the first exited.
The source fixture used two local roots and synthetic NFS observations.
Its records are `verify-overlap/n3.aGhs/{c3,c4}-replay.json` under the
same evidence directory. A separate native transient unit retained a live
descendant after its original worker exited. The original cgroup pin
refused retirement until that child exited and the manager removed the unit.
See `unit-pin/c4p8bb3b14aa3d0/receipt.json`. Worker admission remains
globally serialized. Scoped overlap and fallback require separate stage acceptance.
