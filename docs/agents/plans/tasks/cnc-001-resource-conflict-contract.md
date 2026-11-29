# CNC-001: Audit shared resources and specify the conflict contract

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 4: Controlled concurrency](../2026-11-10-plan-controlled-concurrency.md) |
| Depends on | [STG-008](stg-008-target-stage-acceptance.md) |
| Owner | Stage 4 architecture and safety review |

## Outcome

Identify every resource previously protected by the global archive lock before narrowing exclusion.

## Required context

STG-008; `locking.py`, command/sync/publication/verification/repair/recovery/retention/cache code; AD-17 and related current amendments; stage-4 design and recovery reference.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Trace all filesystem and DB mutations by sync, verify, metadata refresh, prune, purge, repair, recovery, probes and initialization. Include shared catalogs, generation counters and cache temporaries.
2. Assign each resource a target/repository/publication/capacity-domain scope, owner and conflict rule; retain global exclusion wherever evidence is incomplete.
3. Specify one-host target ownership, local process-lifetime locks, producer joining, SQL attempt fencing and a total resource acquisition order.
4. Define supported same-SHA deduplication, current-reference ordering, maintenance pins and initial concurrency budgets; exclude same-repository parallel mutation.
5. Amend contracts/ADRs deliberately and define serial-mode fallback and protected lock-handover prerequisites.

## Acceptance criteria

- Every formerly globally protected mutation has an explicit tested ownership rule.
- The design distinguishes SQL lease expiry from actual filesystem fencing.
- The overlap matrix covers sync/verify/prune/purge/repair/GC, not only two downloads.
- No narrower lock is enabled by this specification-only package.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Reviewed AD-17/19, FS-19/20, INV-004/007/015/024/025/026 and decisions
168, 176 and 183. [Decision 184](../../../adr/decision-184.md) retains the
single host, original lock, provider registration and sole SQL writer. The
phase matrix specifies preconditions for a future implementation. The
current runtime and schema are unchanged.

## Human documentation

Created [archive ownership](../../../archive-ownership.md) as the writer
architecture reference for command effects and drain/transition prerequisites.
Updated architecture, invariants, the ADR index, AD-17 and decision 183 to
route readers there. Retained all operator runbooks and examples. There is
no new configuration switch, command, installation procedure or user-visible
behavior in this package.

## Validation

All observations used login-user fixtures on local storage.

| Layer | Procedure and observed result |
| --- | --- |
| Unit | `rtk proxy .venv/bin/pytest -q tests/unit/test_archive_ownership_contract.py`: 79 passed, including same-target conflicts, distinct repositories, target-wide and global barriers, invalid order and stale original-flock owners. This is a specification model. |
| Integration | `rtk proxy env PYTHONPATH=src:. /home/tyler/Projects/hfcache/.venv/bin/python -m pytest -q tests/unit/test_serial_effect_ownership.py` in the isolated test checkout: 5 passed. An initial purge expectation assumed an individual ref rename. The observed operation moved the refs directory; the corrected expectation checks the directory. The trace observes namespace changes. Direct writes and mode changes require the storage/initialization regressions in the gate. |
| Functional | `rtk proxy .venv/bin/pytest -q tests/unit/test_command_locking.py tests/unit/test_command_services.py tests/unit/test_borrowed_archive_lock.py tests/unit/test_synchronize.py::test_runner_drain_joins_real_sync_producer_before_releasing_archive_lock`: 29 passed. The gated producer prevented reacquisition during drain. Stopped descendant, recovery, provider egress and original-lock fixtures also passed (command below). Reviewed proposed enable/drain/fallback against the serial lifecycle. Actual scoped fallback belongs to CNC-008. |
| Documentation | `rtk proxy .venv/bin/python scripts/check-docs.py`: 244 human documents and 44 helpers passed on initial assembly. |
| Repository gate | Passed `rtk proxy scripts/check.sh` on `c9ef0b1b58e2`: 19312 passed, 52 deselected in 6618.08s, successful sdist/wheel build and three locked installation profiles. Stage 4 strict acceptance remains with CNC-008. |

The additional serial functional run used the following command in the
isolated test checkout (nine parametrized cases passed in 74.33 seconds).

```sh
rtk proxy env PYTHONPATH=src:. /home/tyler/Projects/hfcache/.venv/bin/python -m pytest -q \
  tests/unit/test_job_recovery_functional.py::test_actual_actions_retry_frozen_subset_cancel_and_schedule_restart \
  tests/unit/test_synchronize.py::test_runner_drain_joins_real_sync_producer_before_releasing_archive_lock \
  tests/unit/test_job_controller.py::test_suspicion_and_drain_keep_global_slot_and_accept_reports \
  tests/unit/test_job_process.py::test_living_session_descendant_blocks_proof_after_original_peer_exits \
  tests/unit/test_database_authority_fencing.py::test_borrowed_startup_requires_actual_original_flock_and_keeps_original_held \
  tests/unit/test_storage_provider_serial_driver.py::test_selected_owner_holds_across_lost_egress_until_read_only_completion
```

## Execution notes and interruption handoff

2026-11-28. Verified the STG-008 adoption at `3fd6b34`, tree
`4b667a25518b1b57e9515be10572791d61bd4410`, against the retained successful
strict gate. Five pre-existing planning/selector edits were present. The
working tree contained no product changes. Mutation auditing runs with the
original scheduler, SQL slot and archive lock. The independent review
added an actual SDK deletion case. With the model cache already reclaimed,
pruning the model removed the dataset's cached copy of the same SHA
while its immutable published bytes remained intact. The five integrated
instrumentation tests with that case passed in 6.17 seconds. Twelve local
serial effect, same-SHA prefetch and job recovery functional cases passed
in 84.90 seconds on the preceding test revision. The first gate candidate
(`f5f962e7`) passed formatting, lint, types and docs and was superseded
during pytest to include the strengthened deletion case.

## Completion evidence

The global scheduler and lock remain in force. The operator authorized the
test NFS exports for Stage 4 and excluded production exports. The owned
fixture preparation identified the two existing test children, their UUIDs,
FSIDs and shared capacity domain. Its read-only check covered 41 mount
namespaces. The previous case was retired and neither writable child was
mounted. Fresh case enrollment, product overlap and NFS acceptance remain
outstanding.

The first full attempt on the strengthened candidate, tree
`c9ef0b1b58e2fb844321f576c86b84c8c64e137f`, passed format, lint, types,
documentation and the new tests. It stopped at 81% of 19,312 selected cases
when the live writer's local filesystem reached 1.5 GiB available. The
service exited on SIGTERM. This is an incomplete gate. After the original
test cgroup stopped, 1,958 large fixture files were archived and verified
before reclaiming 3,500,158,976 allocated bytes. The stopped-run package,
manifests and kernel closure receipts are retained at
`/var/tmp/c4.i2IkZE/archiver/gate2-package/`.

The alternative tmpfs test database was correctly refused. The XFS retry
uses the ordinary suite. Its external pytest hook retires a function-scoped
temporary directory only after setup, call and teardown all pass and the
original directory identity matches. It preserves failed and skipped
evidence. The workaround passed 248 representative tests before the complete
same-tree retry at `/var/tmp/c4.i2IkZE/3/`. That run finished 19,270 passed,
42 failed and 52 deselected in 6,541.47 seconds. All failures occurred in
protected provisioning/asset/route fixtures whose source tree was under
the world-writable `/var/tmp` ancestor. The source tree must be under a
protected local parent. Keep the failing gate and its log for comparison.
All 42 failing cases passed in a focused rerun of 132 tests under the new
protected parent. The source manifest of 2,161 inputs verified before and
after. The full retry uses `/var/local/c4.i2IkZE/4` for source and
`/var/tmp/c4.i2IkZE/4` for temporary data and gate evidence.

Independent fixture preparation has a measured-work interval verifier, a
private 2 MiB filesystem with observed ENOSPC and recovered capacity across
two roots, and a loopback Hub with two SHA-resolved repositories. These
exercise fixture instrumentation. They do not establish product overlap,
reservation behavior, or scoped-to-serial fallback.

The selected schema-19 serial reference at `3fd6b34` admitted two unrelated
jobs. After 24 acknowledged transfer bytes the first worker still held both
original flocks. The second process received `idle/busy`, stayed queued
with zero attempts, and claimed epoch 2 after the first process was reaped.
Both distinct 4,160-byte publications verified against their manifests.
The processes exited and left no worker threads. Reproduction and the
exact source selection are in `/var/tmp/c4.i2IkZE/serial-baseline/README.md`
with `case1/result.json` SHA-256
`128d7ee01e4a42946768b6418a9b360672d70ce571763b0800766a45e9262130`.
This is the precedent for the later fallback comparison.

Accepted 2026-11-29. The original local lock and single SQL slot remain
mandatory. The gate on the protected source completed with exit zero and
verified all 2,161 inputs. The local source manifest and terminal
receipt are in `/var/tmp/c4.i2IkZE/4/`. The gate log SHA-256 is
`8900f3ef928c440d73faa462969060699824443f2fd1233214a074a1de98d914`. Only the task evidence and selector
were updated after that gate. Select CNC-002 for the serial refactor.
