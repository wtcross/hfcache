# Current plan

| Field | Value |
| --- | --- |
| State | active |
| Active plan | [Stage 4: Controlled concurrency](2026-11-10-plan-controlled-concurrency.md) |
| Current task | [CNC-005](tasks/cnc-005-publication-and-maintenance.md) |
| Next action | Run the exact candidate's strict web/build gate on an idle provisioned builder. Independently obtain approval for the [old-case disposition](tasks/cnc-005-publication-and-maintenance.md#december-7-amendment-and-installed-disposition-proposal), prove test-4 then test-3 withdrawal and independent absence, then reserve a fresh installed case. |
| Blocker | The old test-4 broker still holds operation `d79d3a0e3ba14842b85edb563114a31b`, mount `1969` and the lock required to withdraw test-3 mount `1793`. Administrative decommission has not been authorized. Source qualification needs sufficient local scratch and an idle executor. |
| Last completed plan | [Stage 3: Multiple storage targets](2026-11-10-plan-multiple-storage-targets.md) (completed 2026-11-28) |
| Last completed task | [CNC-004](tasks/cnc-004-capacity-and-fair-scheduler.md) |
| Latest evidence | [CNC-005 execution notes](tasks/cnc-005-publication-and-maintenance.md#execution-notes-and-interruption-handoff), [progress log](../progress.md), [pre-reduction selector snapshot](../history/current-selector-before-2026-12-02/current.md) |
| Branch | cnc-005-publication-maintenance-2026-12-03 |
| Updated | 2026-12-07 |

## Live safety holds

- The operator authorized one additional protected creator attempt on December 4.
  Both children passed initialization and validation. Preserve them for installed
  acceptance. The task record retains both earlier refusals.
- Installed case `2e8827fdfd3e` retains the test-4 mount, original provider
  operation and archive lease. Preserve their custody pending the specifically
  authorized administrative disposition for the installed predecessor.
- Test-2 carries a separate custody obligation: its original mount and lock
  remain in their original custody pending the documented recovery
  prerequisites. Preserve that mount and lock with their original owner.
- Preserve task identities, failed counterexamples, provenance and the
  lock/mount custody evidence in the task record, progress log and retained
  snapshot. Do not infer acceptance from a local fixture or omit a failed case.
- The [December 7 log reconciliation](tasks/cnc-005-publication-and-maintenance.md#historical-strict-gate-correction)
  corrects the December 6 summary. The prior full-gate failures and isolated
  passes retain their original logs. CNC-005 remains active, with CNC-006
  and CNC-008 pending.
