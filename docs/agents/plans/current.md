# Current plan

| Field | Value |
| --- | --- |
| State | active |
| Active plan | [Stage 4: Controlled concurrency](2026-11-10-plan-controlled-concurrency.md) |
| Current task | [CNC-005](tasks/cnc-005-publication-and-maintenance.md) |
| Next action | Continue locally authorized CNC-005 publication and maintenance work. Do not begin installed CNC-005 validation until the blocker clears. |
| Blocker | Installed CNC-005 validation requires the approved child-creation grant for UID/GID 1000:1000 on test-3 and test-4. |
| Last completed plan | [Stage 3: Multiple storage targets](2026-11-10-plan-multiple-storage-targets.md) (completed 2026-11-28) |
| Last completed task | [CNC-004](tasks/cnc-004-capacity-and-fair-scheduler.md) |
| Latest evidence | [CNC-005 execution notes](tasks/cnc-005-publication-and-maintenance.md#execution-notes-and-interruption-handoff), [progress log](../progress.md), [pre-reduction selector snapshot](../history/current-selector-before-2026-12-02/current.md) |
| Branch | remediation/public-readiness-2026-12-02 |
| Updated | 2026-12-02 |

## Live safety holds

- CNC-005 remains active. Test-3 and test-4 remain blocked until the approved
  child-creation grant is recorded; local source checks do not establish
  installed qualification.
- Test-2 carries a separate custody obligation: its original mount and lock
  remain in their original custody pending the documented recovery
  prerequisites. Do not mount, unmount, relink, unlock or otherwise operate on
  test-2, test-3 or test-4 under this remediation.
- Preserve task identities, failed counterexamples, provenance and the
  lock/mount custody evidence in the task record, progress log and retained
  snapshot. Do not infer acceptance from a local fixture or omit a failed case.
