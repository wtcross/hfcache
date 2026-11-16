# Current plan

| Field | Value |
| --- | --- |
| State | active |
| Active plan | [Stage 3: Multiple storage targets](2026-11-10-plan-multiple-storage-targets.md) |
| Current task | [STG-003](tasks/stg-003-host-storage-provider.md) (next eligible after this commit) |
| Next action | Finish green STG-002 local delivery, then read and activate STG-003 |
| Last completed plan | [Stage 2: Database-owned configuration and jobs](2026-11-10-plan-database-owned-configuration-and-jobs.md) (completed 2026-11-14) |
| Last completed task | [STG-002](tasks/stg-002-target-state-and-placements.md) (this local commit) |
| Branch | main |
| Updated | 2026-11-16 |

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

STG-002 activated on clean `0336a90` after green STG-001 local delivery. Task002 owns current status/dependencies/evidence and capacity planning; no additional stage or host authority is activated.

STG-002 implementation and focused validation are integrated but unaccepted.
The first strict web/build gate failed on frozen source `6e027a8346c9fb68…`.
Reviewed corrections are integrated; the complete second gate failed on frozen
source `095efcd7e9b7332f…`: two MCP route-expectation failures, 13,976 passes.
Its actual command joined with exit1 and independent fresh closure passed as
`STOPPED_GATE_FAILED`; no gate acceptance follows. The minimal MCP expectation
correction passed its whole five-case module and fresh process checks and is now
integrated. Gate3 on frozen source `c538acff4a34272e…` finished with13,977 passes
and one setup error: a process fixture read empty JSON during non-atomic readiness
publication. Actual command exit1 and fresh `STOPPED_GATE_FAILED` closure are
retained. The producer-side atomic publication correction passed all20 process
cases and fresh closure and is integrated. Gate4 on frozen source
`d34d94164ff50f33…` joined exit1 after backend, installations, web unit/component/
build,16 source-browser and zoom checks passed. Its first real API read fixture
failed on a stale expected942 versus actual983 serialized-model count; later
API workflows/build smoke did not run. Fresh reached-web closure passed as
ca7ecffa after preserving the first scope-classification hold. The exact count
correction is now integrated on frozen source6b77da4d. The whole two-prefix
read fixture passed16 cases and actual44698 joined0. Fresh focused closure passed
as e214b2c4 (actual88333join0). The bounded capacity inventory and standardG4
capture and all30 reviewed preservation batches completed; fresh post-action
proof261ac passed4,855 actual identities/694 scopes. Additional bounded metadata
inventory completed; additional capacity and a complete green rerun remain required.
All19 reviewed standalone-image preservation batches subsequently joined0,
recovering757,526,528 net bytes. Their independent post-outer proof5918 passed
5,001 identities/700 scopes, original absences/raw controls/archive custody and
source/tool checks before/after. Home4,344,705,024 bytes remains below the planned run budget.
A default-run budget review preceded
gate4; the earlier allowance included optional large-catalog inputs. Required
checks, security, concurrency and hard launcher floors are unchanged.
Canonical commands, failures, correction evidence
and human-page dispositions are in the task record.
No next task is active until this package passes its gate and fresh independent
source/process/fixture closure. Both authorized test exports remain untouched.

Additional531 capture82222/custody78938 and fixed909 metadata37080 joined0. The
12-batch preservation runner72638 joined1 after six individually successful
batches because snapshot monitoring hit ESRCH; no next action ran. Canonical
STG-002 evidence retains partial05c41403 and requires fresh5148-birth/full-scope
partial closure and remaining-only admission. No task acceptance or full gate
follows; both NFS exports remain untouched.

Corrected all12 observer92708 joined0 asf92d829f/c0be1114:5247knownbirths/707scopes,
531absences/12archives/966raw controls andsource1270+13tools beforeafter. Initial
monitor failure remains historical. STG-002 stillrequires additionalcapacity and
whole strictgate; private759 source-only preparation next, no stageacceptance.


Latest STG-002 capacity checkpoint: private759 retry84828 and finalobserver89360 both actualexit0; canonical task retains all failed attempts and proof3cd66087/outer6a820457 (5538births/707scopes/759absences/16archives/1523raw/source1270+13tools beforeafter/FD0). Home5.293GB still below planned5.906GB. Bounded read-only two-owned-worktree-environment metadata inspection is next; no cleanup authorization or task acceptance inferred. Full strict gate, STG003–008 and actualtwoNFS checks remain required.


Latest capacity evidence supersedes allocated-byte estimates: actual XFS FIEMAP pairs share56684544B, so even the complete finite environment plan plus zero-cost removal of all8large old reports cannot meet the unchanged5.5GiB planning floor. Current helper is PREPARED_UNUSED; no environment cleanup/capture/tests ran. STG-002 owns full commands, physical math and peer review387c1520. Full gate remains blocked; bounded source preflight of remaining individual functional journeys continues independently. Stage3 is unaccepted; stages4–5 remain draft.


Latest functional checkpoint: whole job-observation27106 and independent13774 both actualexit0; canonicalSTG002 proof27738d0a/outer2d2749bd establishes5627identities/715scopes, source1270+13tools and typedbothprefixclosure. Fullstrictgate remainsphysicalcapacityblocked; exactsix-env24757FIEMAP metadata probe isnext, noenv/opaquefixturecaptureorcleanup admitted. Stage3 remainsactive, STG003–008unstarted and bothauthorizedNFSexportsuntouched.


Execution is blocked at STG-002. Canonical task evidence records unchanged6b77/1270 source, passed focused indexed/observation/recovery closures, database preflight73213 failure before app, unrun reviewed database-v2 and disabled/unrun16-build v2. Fresh prerequisite auditeedb3327 confirms Home5,129,367,552B below the5.5GiB planning floor and current session71 mediator3990073/start98200722 still unqualified by the frozen guard. No exception, signal or host/security action was added. Source/static handoff is complete; goal remains the full STG001–008 scope, with no stage acceptance or selection clearing. Both test exports remain untouched; stages4–5 stay draft.


The user resumed Stage3 after authorized old-fixture cleanup restored capacity. STG-002 is in progress/unaccepted. Native owned fixture/process controls apply to new source validation; historical private wrapper lineage and failed results are retained. Canonical task and .scratch/stg-002/current-handoff.json own the current finite validation protocol. No later task, host, publication or deployment authority is inferred.


Latest native validation: six DB journeys passed23397exit0; first native strict run98660 failed only two HTTP fixture containment cases with13,976passes and unchanged source. Corrected two test-owned fixture roots passed all3focused cases14625exit0. CASv1 actual3e0d6bexit0; accepted-target-rename v2 is reviewed/unrun. Entire corrected strict gate18654 is running on frozen7ad411/1270 with fresh external .s3g2. Canonical task/handoff retain exact failures, fixes and actual outcomes. STG-002 remains in progress/unaccepted; no later task or host/publication authority is activated.


STG-002 source/owned acceptance completed2026-11-16 in this green local delivery. Exact task/audit records bind source7ad411/1270, strict28phase18654native0/outer0, all13978backend/5051combinedweb/16browser/16build and3lockedprofiles, current five real API fixture families and accepted-original-target CASv2. Earlier failures remain retained. STG003 is next eligible after local commit; read its task before activation/implementation. Stage3 remains active/unaccepted and stages4–5 draft. Both supplied NFS exports are untouched; all required actual provider/NFS and later packages remain. No production, NAS configuration, deployment/publication/push or live-schedule authority is added.
