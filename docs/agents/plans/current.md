# Current plan

| Field | Value |
| --- | --- |
| State | active |
| Active plan | [Stage 2: Database-owned configuration and jobs](2026-11-10-plan-database-owned-configuration-and-jobs.md) |
| Current task | [DBJ-009](tasks/dbj-009-authoritative-state-adversarial.md) |
| Blocker | none; DBJ-009 accepted, local delivery in progress |
| Last completed plan | [Stage 1: Database-backed reads](2026-11-10-plan-database-backed-reads.md) (completed 2026-11-11) |
| Last completed task | [DBJ-008](tasks/dbj-008-simple-job-and-config-ui.md) |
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
