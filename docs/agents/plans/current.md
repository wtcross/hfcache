# Current plan

| Field | Value |
| --- | --- |
| State | active |
| Active plan | [Stage 4: Controlled concurrency](2026-11-10-plan-controlled-concurrency.md) |
| Current task | [CNC-005](tasks/cnc-005-publication-and-maintenance.md) |
| Next action | Do not rerun the full source gate on this loaded writer. The last full gate passed 19,725 Python tests but failed one load-sensitive effect-role cohort case that passed in isolation; the component suite passes all 5,367 tests with `VITEST_MAX_WORKERS=2`. The original test-4 owner must establish a supported terminal disposition before test-3 withdrawal, independent absence and a fresh successor reservation. Re-run the full gate on an idle host before claiming acceptance. |
| Blocker | Installed test-4 operation `d79d3a0e3ba14842b85edb563114a31b` holds mount `1969` and the shared archive lock; test-3 mount `1793` and its parked owner cannot withdraw until that lock is released. No supported continuation or ordinary withdrawal is exposed. The exact-tree source gate has no clean full run because of load-sensitive test failures that pass in isolation. |
| Last completed plan | [Stage 3: Multiple storage targets](2026-11-10-plan-multiple-storage-targets.md) (completed 2026-11-28) |
| Last completed task | [CNC-004](tasks/cnc-004-capacity-and-fair-scheduler.md) |
| Latest evidence | [CNC-005 execution notes](tasks/cnc-005-publication-and-maintenance.md#execution-notes-and-interruption-handoff), [progress log](../progress.md), [pre-reduction selector snapshot](../history/current-selector-before-2026-12-02/current.md) |
| Branch | cnc-005-publication-maintenance-2026-12-03 |
| Updated | 2026-12-06 |

## Live safety holds

- The operator authorized one additional protected creator attempt on December 4.
  Both children passed initialization and validation. Preserve them for installed
  acceptance. The task record retains both earlier refusals.
- Installed case `2e8827fdfd3e` retains the test-4 mount, original provider
  operation and archive lease. Preserve their custody until the original owner
  can establish an ordinary terminal outcome.
- Test-2 carries a separate custody obligation: its original mount and lock
  remain in their original custody pending the documented recovery
  prerequisites. Preserve that mount and lock with their original owner.
- Preserve task identities, failed counterexamples, provenance and the
  lock/mount custody evidence in the task record, progress log and retained
  snapshot. Do not infer acceptance from a local fixture or omit a failed case.
- The source gate has not passed as a complete command. Four exact-tree runs
  are retained; the isolated component and effect-role reruns pass, but they
  do not replace the full gate. Do not mark CNC-005 complete or push a
  production release from this candidate.
