# Current plan

| Field | Value |
| --- | --- |
| State | active |
| Active plan | [Stage 4: Controlled concurrency](2026-11-10-plan-controlled-concurrency.md) |
| Current task | [CNC-005](tasks/cnc-005-publication-and-maintenance.md) |
| Next action | When installed qualification resumes, independently recheck both designated exports before reserving a fresh case for the qualified diagnostic wheel and capsule. |
| Blocker | The diagnostic source gate passed. Case `3b1acf051a45` and its fenced recovery reservation are retired. Installed acceptance still requires a fresh reservation and the outstanding workload scenarios. |
| Last completed plan | [Stage 3: Multiple storage targets](2026-11-10-plan-multiple-storage-targets.md) (completed 2026-11-28) |
| Last completed task | [CNC-004](tasks/cnc-004-capacity-and-fair-scheduler.md) |
| Latest evidence | [December 10 diagnostic source qualification](tasks/cnc-005-publication-and-maintenance.md#december-10-diagnostic-source-qualification), [December 10 administrative journal disposition](tasks/cnc-005-publication-and-maintenance.md#december-10-administrative-journal-disposition), [December 10 stopped-attempt disposition preimage](tasks/cnc-005-publication-and-maintenance.md#december-10-stopped-attempt-disposition-preimage), [December 10 installed control loss before publication](tasks/cnc-005-publication-and-maintenance.md#december-10-installed-control-loss-before-publication), [progress log](../progress.md) |
| Branch | cnc-005-publication-maintenance-2026-12-03 |
| Updated | 2026-12-11 |

## Live safety holds

- Case `3b1acf051a45` and recovery custody `7ead7b4564d7` are permanently
  fenced and physically retired. Preserve the original SQL, historical
  allocations, terminal journal evidence and root-only custody bundle.
  Independently recheck both designated exports before the next reservation.
- The [December 9 amendment](tasks/cnc-005-publication-and-maintenance.md#december-9-source-gate-and-installed-supervisor-refusal)
  records the successful source gate, the two subsequent journal dispositions
  and the new installed failure. Preserve prior cases, receipts and failed checks.
- Case `978cf51b3a3d` is permanently physically retired. Its request, scope,
  authority, four SQL snapshots, seven journals, original lock inodes,
  persistent masks, two ordinary withdrawal receipts and independent absence
  survey remain in the retained execution bundle. Do not restore the selection.
  The successor was reserved after the selected source passed its strict gate.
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
