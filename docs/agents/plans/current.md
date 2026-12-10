# Current plan

| Field | Value |
| --- | --- |
| State | active |
| Active plan | [Stage 4: Controlled concurrency](2026-11-10-plan-controlled-concurrency.md) |
| Current task | [CNC-005](tasks/cnc-005-publication-and-maintenance.md) |
| Next action | Pass the strict web/build gate on the final lock-observation candidate, then reserve a fresh exact-artifact installed workload and complete publication, verification, maintenance, interruption/recovery and independent consumer copies. |
| Blocker | The first strict run of candidate `09c1db6` failed one actor test after 19,778 passes. That case and its full actor module pass separately. The old installed case `978cf51b3a3d` is physically retired; the remaining installed workload is still pending. |
| Last completed plan | [Stage 3: Multiple storage targets](2026-11-10-plan-multiple-storage-targets.md) (completed 2026-11-28) |
| Last completed task | [CNC-004](tasks/cnc-004-capacity-and-fair-scheduler.md) |
| Latest evidence | [December 10 lock-candidate gate failure and case disposition](tasks/cnc-005-publication-and-maintenance.md#december-10-lock-candidate-gate-failure-and-case-disposition), [December 9 source gate and installed supervisor refusal](tasks/cnc-005-publication-and-maintenance.md#december-9-source-gate-and-installed-supervisor-refusal), [progress log](../progress.md), [pre-reduction selector snapshot](../history/current-selector-before-2026-12-02/current.md) |
| Branch | cnc-005-publication-maintenance-2026-12-03 |
| Updated | 2026-12-10 |

## Live safety holds

- The [December 9 amendment](tasks/cnc-005-publication-and-maintenance.md#december-9-source-gate-and-installed-supervisor-refusal)
  records the successful source gate, the two subsequent journal dispositions
  and the new installed failure. Preserve prior cases, receipts and failed checks.
- Case `978cf51b3a3d` is permanently physically retired. Its request, scope,
  authority, four SQL snapshots, seven journals, original lock inodes,
  persistent masks, two ordinary withdrawal receipts and independent absence
  survey remain in the retained execution bundle. Do not restore the selection.
  A successor reservation still requires the final strict source gate.
- The operator authorized one additional protected creator attempt on December 4.
  Both children passed initialization and validation. Preserve them for installed
  acceptance. The task record retains both earlier refusals.
- Preserve the inhibited original case `2e8827fdfd3e`, its disposition and
  its historical SQL row. Both mounts were independently absent before the
  subsequent reservation. The authorized `cdcf89c2a477` disposition and its
  original locks, journals and immutable evidence stay in custody. Case
  `3a920ba8b200` has a separate ordinary disposition. Preserve its original
  allocator, control store, journals and closed host search grant. Independently
  recheck the designated filesystems before each fresh reservation.
- Test-2 carries a separate custody obligation: its original mount and lock
  remain in their original custody pending the documented recovery
  prerequisites. Preserve that mount and lock with their original owner.
- Case `6cda6855e97e` withdrew both children. Preserve its original allocator,
  locks, provider journals, pre-cancellation backup and ordinary disposition.
  Case `a20a4e618685` also withdrew both children. Preserve its failed
  planning evidence, original controls and independent closure survey.
  Case `c353e8bec420` also closed ordinarily. Preserve both original
  locks, the pre-cancellation backup and the separate 45-namespace survey.
  Case `fe50d7b22cdf` also retired ordinarily. Preserve its refused claims,
  two cancelled jobs, original controls and 46-namespace closure survey.
  Recheck both exports immediately before the next reservation.
- Case `f1251752d97f` is permanently fenced. The operator approved both
  original observers and then the entire disposable installation's retirement.
  Preserve the allocator, both control stores, lock inodes, open journals and
  adopted workspaces. The original test-3 holder exited after test-4 withdrawal.
  Check both filesystems and inspect the four original journals before admitting
  work to a successor. The original database retains zero application recovery
  decisions for these jobs.
- Preserve task identities, failed counterexamples, provenance and the
  lock/mount custody evidence in the task record, progress log and retained
  snapshot. Do not infer acceptance from a local fixture or omit a failed case.
- The [December 7 log reconciliation](tasks/cnc-005-publication-and-maintenance.md#historical-strict-gate-correction)
  corrects the December 6 summary. The prior full-gate failures and isolated
  passes retain their original logs. CNC-005 remains active, with CNC-006
  and CNC-008 pending.
