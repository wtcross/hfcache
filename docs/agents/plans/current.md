# Current plan

| Field | Value |
| --- | --- |
| State | active |
| Active plan | [Stage 3: Multiple storage targets](2026-11-10-plan-multiple-storage-targets.md) |
| Current task | [STG-002](tasks/stg-002-target-state-and-placements.md) (next eligible; not started) |
| Blocker | None |
| Last completed plan | [Stage 2: Database-owned configuration and jobs](2026-11-10-plan-database-owned-configuration-and-jobs.md) (completed 2026-11-14) |
| Last completed task | [STG-001](tasks/stg-001-target-contracts.md) (this local commit) |
| Branch | main |
| Updated | 2026-11-14 |

The 2026-11-11 user instruction authorizes stage-2 implementation, migration/restore
drills and owned validation. Task records own status, dependencies and evidence.
Stages 3–5 remain draft. No push, publication, deployment, calendars, live mount/security
changes, archive initialization or production-data access is authorized.

Activation reconciled baseline `2488e71`: no tracked modifications, no active
selection, and only the supplied untracked planning bundle. No DBR ID/path
collisions exist outside the supplied records. Preserve all prior agent history.
Prior installed manual-writer acceptance and production holds remain historical;
they are neither renewed authority nor evidence for indexed reads. The previous
completed [recovery publication](2026-11-05-plan-publish-job-recovery.md) remains
retained. Stage1 is accepted against its final source/owned checks in DBR-010.
Installed rollout actions remain separately authorized. Later stages remain draft.

Stage2 activation reconciled clean main `01f94de` with completed DBR-010 and no
active selection or competing changes. Stage1 schema has four checksummed migrations
in `read_database.py`; its projection remains derived until explicit authority
cutover. Source and owned fixtures only; retained installed evidence is historical.

Stage2 source/owned acceptance completed in DBJ010 as this local commit. Selection
is empty; execution stops. Stages3–5 remain draft. No publication, deployment,
production-data, live-schedule, NAS/mount/security or existing-archive-initialization
authority follows. Earlier activation/reconciliation history remains above.

Stage3 activated 2026-11-14 by the current explicit user instruction against clean
main `ca22614`, completed DBJ-010 and empty selection. Only this plan is active;
stages4–5 remain draft. Reconcile schema12, SQL-owned intent, typed workers and
backup boundaries before target implementation. Canonical status/evidence belongs
to the selected task. Bounded constrained-provider operations on the two supplied
development exports are authorized at dedicated managed test mountpoints, with
owned fixture writes only. Production mounts/exports/data, NAS configuration,
publication, deployment and schedule activation remain outside scope. Earlier
stage-specific authority statements above are retained history.

STG-001 contract/validator acceptance completed2026-11-14 on frozen1,245-input
source9568dbf2, actual --with-build gate0 (13830backend/16build/3locked profiles),
fresh source/outer-exit/251-scope drain proof67930375. Canonical evidence and
exhaustive singleton migration dispositions remain in STG-001. No target-resource,
provider, UI or actual NFS acceptance is inferred. STG-002 is next eligible after
this green local delivery; read its task before implementation. Stage3 remains
active, stages4–5 draft, and all deployment/publication/production/NAS/security/
schedule boundaries remain unchanged.
