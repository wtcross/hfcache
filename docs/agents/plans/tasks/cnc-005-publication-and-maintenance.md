# CNC-005: Serialize publication and coordinate maintenance safely

| Field | Value |
| --- | --- |
| Status | active. Acceptance remains pending. |
| Plan | [Stage 4: Controlled concurrency](../2026-11-10-plan-controlled-concurrency.md) |
| Depends on | [CNC-004](cnc-004-capacity-and-fair-scheduler.md) |
| Owner | Stage 4 publication and maintenance, one agent under the November 30 assignment |

## Outcome

Keep publication, current references and deletion correct while unrelated transfers overlap.

## Required context

CNC-001 through CNC-004; publication generation/reference code, retention/repair/GC/verification and stage-2 external-effect recovery bridge.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement the short target publication authority with immutable generation allocation and expected-reference/version checks; no download/hash work is held under its commit guard.
2. Prevent stale/older attempts from replacing newer intended current state and deduplicate identical resolved revisions without suppressing required verification/publication identity.
3. Add exact-publication active-use pins and maintenance exclusions so prune/purge/repair/GC cannot delete active staging/cache/publications or violate existing repair grace rules.
4. Preserve full snapshot verification and target-local atomic publication ordering; commit SQL outcome only after exact effect evidence and retain recovery checkpoints.
5. Make verification/report/catalog updates safe under concurrent unrelated publication; remove legacy global JSON merge races or keep explicit serialization.
6. Test broad maintenance with multiple active producers and cancellation/drain without relaxing unexplained-evidence preservation.

## Acceptance criteria

- December 7 prerequisite. Through an authenticated supported control path, retire
  the original managed realization after mount-helper retirement with positive
  proof validation never started, exact mount withdrawal and a durable disposition.
  Exercise partial launch, lost replies, duplicate requests, changed ownership and
  failed withdrawal. Conflicting admissions remain excluded until qualified closure.
- Independently reproduce the cohort file handoff, fix ordinary and cleanup
  publication, and run the full strict web/build command on the identified candidate
  in a provisioned idle environment. Reconcile historical summaries with raw logs.
- Preserve a reproducible installed workload harness. For the old broker obtain
  specific operator authority for case-local fencing, service retirement and
  ordinary withdrawal. Preserve both control stores, original journals, mount and
  lock identities. Resolve test-4 first, then the parked test-3 owner, independently
  observe both mounts absent, and qualify a fresh exact-artifact reservation before
  running the required installed scenarios. Test-2 and production are out of scope.

- Overlapping independent transfers cannot corrupt current refs, generations or manifest identity.
- Retention/repair/GC cannot reclaim resources still owned by active attempts or protected consumers.
- All database/filesystem crash windows retain deterministic reconciliation or an explicit scoped hold.
- Lock duration excludes long transfer/hash work and remains observable.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update publication/retention/recovery contracts and maintenance task guides with changed waiting behavior. Preserve deletion warnings and consumer-copy guarantees in their canonical human locations.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

The procedures below are planned requirements, not executed tests. Add test cases to
the existing appropriate suites, then record their real file paths and exact commands.
Use real SQLite/process/storage boundaries where the procedure requires them; mocks
do not prove those properties. Full details are in the
[testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Required procedure | Result | Evidence |
| --- | --- | --- | --- |
| Unit | Test expected-reference checks, generation uniqueness, pins, maintenance conflict rules and stale finalization. | passed | The focused local run `pytest -q tests/unit/test_scoped_workspace.py tests/unit/test_scoped_publication.py tests/unit/test_job_effect_admission.py` passed 45 tests. It covers native Verify report/catalog persistence, private verification-guard sample/resample/replay over a real socket, stale publication negotiation, retained-intent ordering, and controller receipt/plan/report validation. |
| Integration | Inject crashes around publication/ref/SQL commits while unrelated jobs run and maintenance competes. | partial | Local SQLite, process, kernel-range and filesystem cases passed, including the interrupted Verify report/catalog cases and the separate-process publication crash matrix recorded below. The original mounted test-4 case retired. The [December 10 installed case](#december-10-administrative-journal-disposition) retired before the fault and maintenance scenarios. Those checks still require a fresh reservation. |
| Functional | Run actual disposable NFS concurrent sync/verify/prune/repair scenarios and independently verify completed consumer copies. | creator and same-target transfer measurement passed, installed acceptance incomplete | Plan `83ded8863d06` created and validated both fresh children. The earlier refusals retain closure hashes `957f203cf269fcb7c9cab94874fdfb256f97ab9878cdd58cbbacdbf3a782e10f` and `5b6657c10af8895b23378c3df305394d44bee39b65d4b8325ec357da89560759`. The [December 10 run](#december-10-installed-control-loss-before-publication) measured transfer overlap and stopped before publication. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed | `python scripts/check-docs.py` passed for 247 human documents and 45 helpers. The affected human pages and ADRs are listed in the disposition table below. No human page was deleted. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed on both source candidates | The December 5 strict run passed static checks and 19,725 Python tests, then exited 1 with one API read timeout. The exact case passed in isolation. See the December 5 strict source gate outcome. The [December 10 strict run](#final-source-qualification) passed on `9f1c32fe`. The [independent diagnostic source gate](#december-10-diagnostic-source-qualification) passed on `0ada247b`. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

### Human documentation dispositions

| Page | Disposition | Check |
| --- | --- | --- |
| `docs/architecture.md` | update | Records the scoped Verify exception to the ordinary verification lock and the changed repair/recovery checkpoint evidence. |
| `docs/invariants.md` | update | Amends `INV-007` for native scoped Verify and records the repair reference/grace checks. |
| `docs/recovery.md` | update | Describes exact stopped-Verify adoption and explicit holds for missing or contradictory report/catalog evidence. |
| `docs/jobs.md` | update | Documents native Verify report/catalog persistence before prepared-effect delivery and the replenished writer rendering path. |
| `docs/archive-ownership.md` | update | Retains the commissioned disposable cohort procedure and adds the replenished supervisor/observer qualification path. |
| `docs/adr/decision-184.md` | update | Adds the scoped Verify catalog sample/commit range and the original-issuer recovery consequences. |
| `docs/adr/ad-13.md` | update | Adds the repair journal, final-switch grace start and cleanup checks. |
| `docs/operations.md` | update | Adds the maintenance drain and unresolved-hold behavior for repair/cache collection. |
| `docs/schemas.md` | update | Documents repair and scoped publication checkpoint fields without changing schema version identity. |
| `docs/deployment-centos-stream-10.md` | update | Adds the joined-workspace and repair rollback boundaries observed in the drills. |

`uv run --locked --extra server --extra mcp python scripts/check-docs.py` passed
for 247 human documents and 45 helpers. No human page was retired or consolidated
out of this change, and the existing consumer-copy and deletion-warning locations
remain canonical.

## Execution notes and interruption handoff

Activated after CNC-004 commit `0567075` passed its full gate. The original
test-export patch from fixture tree `4c004b8ae9f946d7c293e65bb78599ab412e6ad2`
applied cleanly to that commit. Its historical export profiles and the shared
capacity domain for test-3 and test-4 are retained. The last protected creator
attempt returned `EACCES` on each export. The original test-2 mount and lock
remain in their original custody pending the documented recovery prerequisites.

On December 1, the local Sync/purge rehearsal under the original writer lock
preserved generation 1 for a returning SHA, assigned generation 3 to the next
new SHA and preserved all four audit files byte for byte. The previous writer
had reused generation 1 after whole-repository purge. Missing or inconsistent
historical assignments now hold the affected repository. The local receipt is
`generation-replay/observation.json` in the protected resume directory
`/var/tmp/c4.i2IkZE/stage4-resume.7qQ7d1B8`.

The focused pytest run over `tests/unit/test_purge.py`, `test_publish_revision.py`,
`test_synchronize.py`, `test_retention.py` and `test_crash_injection.py`
passed all 272 tests. The four storage-provider fixture suites for plan,
creator, stage and recovery passed 285 tests. The browser wire check passed
338 definitions after updating the audited source digest for repository paths.
The first generation-test fixture produced a catalog conflict before reaching
the allocator. The replacement fixture exercises both conflicts across a real
whole-repository purge.

The next local change binds journal checkpoint 4 to the proposed reference,
the previous current and per-SHA contents, and the staged manifest digest.
Recovery rechecks those values at application, including when the last
physical write preceded its checkpoint. The selected SQL writer refuses a
superseded request before acknowledging a pointer checkpoint. It uses the
existing permanent per-job admission order, item and target storage binding.
An independent target accepted the same repository name. No SQL schema change
was needed for this comparison. The verifier keeps its three original
descriptors until its preparation receipt is sealed.

The six-suite pytest run covered publication, crash injection, retention, Sync,
purge and target job schema (297 passed). The pin and kernel-lock run covered
`tests/unit/test_scoped_workspace.py`, `test_scoped_domain.py` and
`test_archive_scope.py` (17 passed). The bounded-reference and crash group
passed 10 cases. An initial broad run exposed loss of the staged recovery
manifest after rename. The corrected writer retains the original staged copy
and promotes a separately synced and measured inode. Receipts are in
`comparison-final-focus.log`, `exact-verify-pins.log` and
`bounded-comparison.log` in the protected resume directory.

In `publication-guard.gUXd5Zsy/observed.json`, two foreground processes
prepared separate 8 MiB model and dataset publications. Preparation
overlapped by 102.46 ms, including 14.15 ms of simultaneous hashing. Pointer
operations took 56.28 and 69.60 ms in separate target commit ranges. Independent
contenders were denied during each commit. Target maintenance required both
owners to retire. The ordinary consumer helper verified both copies in one
attempt, and independent SHA-256 reads matched both manifests and payloads.
Catalog rebuilds were serialized. This local fixture supplied the controller
exchange directly. The installed native exchange remains outstanding.

The format drill in `reference-drill.xOBPuyLu` built the candidate wheel
`191568bd6a84921e1c434c0e1d25407cd1edbe64cdd76ca818bc878bce541ab4`.
Each reader recovered its own interrupted return to a pruned SHA. Released
0.3.12 and the CNC-004 wheel kept generation 6 current. The candidate restored
the intended generation 1. All three closed the original journals. The schema,
recovery, archive ownership, architecture and deployment rollback guides now
describe this boundary. No existing human page was removed.

The maintenance tests exercised a previously issued prune or purge plan after
its selection, retention limit or repository contents changed. The earlier
writer failed all four original cases. The corrected prune, purge and
retention suites passed 49 tests. Three descriptor-replacement cases and a
changed current reference also exercised selection of a retained SHA across
the controller acknowledgment. The broader selection, recovery and fixture
run passed 329 tests (`maintenance-selection-broad.log`).

An interrupted single-revision prune records the selected reference, previous
current and original manifest digest at checkpoint 1. Recovery checks the
physical evidence on both sides of the commit point. The five rollback
conflicts and four post-commit or stale-preview cases preserved the original
evidence. A stale preview that crossed checkpoint 7 was refused before
opening a recovery journal. The transaction, legacy-prune and recovery suites
passed 79 tests. The six independent wheel/release cases in
`prune-drill.CrK164Mk` covered a clean rollback and an intervening
change in current-reference bytes for each reader. Released 0.3.12 and the
CNC-004 wheel restored six revisions in both cases. The candidate restored
six in the clean case and preserved the five visible revisions, both open
journals and the tombstone in the conflicting case. The rollback guide
records the observed compatibility boundary.

The final local run of `pytest -q tests/unit/test_crash_injection.py
tests/unit/test_purge.py tests/unit/test_retention.py` passed 139 tests.
`pyrefly check`, `ruff check .`, `ruff format --check .`,
`python scripts/check-docs.py` and the browser decoder check passed.

## Completion evidence

None. Before marking completed, record the final relevant source/tree identity,
acceptance outcomes, exact unit/integration/functional/gate commands, human-document
dispositions, remaining separately authorized operator actions and commit or explicit
uncommitted-delivery state. Update the existing selector/progress handoff as required
without duplicating task status into a second tracker.

## December 3 protected access attempt

The NAS administrator authorized CNC-005 tests on test-3 and test-4, including
one fresh child creation per export by the protected effective UID/GID
1000:1000 creator and follow-on tests and cleanup on this run's own data.
NAS policy changes were outside the authorization.

Current GitHub main was `d3b91e8` and the dedicated worktree started clean.
The fresh protected schema-2 plan `9bc9f5f1eb90` qualified the immutable
program and payload before mounting. The payload wheel was
`88efb381b1365e9eb39a388fd63a05aa97c882f4b98dd0bf6cadb901fc636490`
from fixture tree `4c004b8ae9f946d7c293e65bb78599ab412e6ad2`.
The program's repository modules matched current main byte for byte. The plan
bound `nas.lab.cross.solutions`, test-3 then test-4 under `/mnt/tank`, and
`nas-lab-tank-test-shared` policy version 1. The observed server and client
addresses matched their recorded endpoints. The initial wrapper invocation
omitted isolated Python and stopped before dispatch. The isolated launcher
requalified and admitted one creator on each export.

| Export | Effective UID:GID | Operation and result |
| --- | --- | --- |
| test-3 | 1000:1000 | Exclusive `mkdirat` of the run-owned fixture child returned `EACCES` |
| test-4 | 1000:1000 | Exclusive `mkdirat` of the run-owned fixture child returned `EACCES` |

Both control mounts drained and ordinarily unmounted. Independent checks
confirmed absence in both mount views, seven retired processes, six retired
cgroups and successful reacquisition of this run's original fixture lock.
The closure archive SHA-256 is
`5b6657c10af8895b23378c3df305394d44bee39b65d4b8325ec357da89560759`.
The original test-2 mount and lock stayed with their owner. Installed job,
maintenance, recovery and consumer-copy acceptance remains blocked. Before
retry, verify that the NAS grants the writer's mapped service identity search
and new-directory creation at the root of both designated test exports and
access to its own newly created child. Retain the original refusal receipts.

## December 3 post-policy-change protected retry

After the operator reported changing test-3, a second fresh protected
schema-2 plan, `e46d099b3322`, requalified the immutable program and payload
before mounting. The program and payload identities were unchanged from the
first attempt. The plan again bound `nas.lab.cross.solutions`, test-3 then
test-4 under `/mnt/tank`, the ordered shared capacity domain and effective
UID/GID `1000:1000`.

The operator supplied the test-3 configuration as: export enabled; mapall user
`hfcache-sync`; mapall group `hfcache-archive`; host access limited to
`192.168.10.90`; dataset permissions `hfcache-sync` rwx, `hfcache-archive` rx,
`other` rx. That configuration should permit creation, so the observed result
contradicts the stated effective access. Test-4's configuration was not supplied
and has not been independently verified as equivalent.

| Export | Effective UID:GID | Operation and result |
| --- | --- | --- |
| test-3 | 1000:1000 | Exclusive `mkdirat` of the run-owned fixture child returned `EACCES`; no child created |
| test-4 | 1000:1000 | Exclusive `mkdirat` of the run-owned fixture child returned `EACCES`; no child created |

Both control mounts were withdrawn with
`physical_close: all-known-native-descriptors-closed`. The retry fixture is
`/var/tmp/hfcache-stage3-fixture-e46d099b3322`; its closure archive SHA-256 is
`957f203cf269fcb7c9cab94874fdfb256f97ab9878cdd58cbbacdbf3a782e10f`.
Ordinary postchecks confirmed controller PID 4110041 absent, no matching
controller cgroup, no test-3/test-4 mount in the host view, and successful
temporary reacquisition of this run's fixture lock. The original test-2 mount
and lock remain untouched with their owner. The earlier refusal closure SHA-256
`5b6657c10af8895b23378c3df305394d44bee39b65d4b8325ec357da89560759` remains
preserved.

Installed acceptance remains blocked before child creation. Do not retry an
unchanged denial, pre-create the child as root, alter ACLs or identity mapping,
substitute another target, or change NAS policy. Minimum required before retry:
the mapped `hfcache-sync` server identity must have write and search permission
on each export root, the same identity must own or have write permission on its
newly created child, and test-4 must be shown equivalent to the supplied test-3
configuration.

## December 3 native Verify recovery implementation

The clean scoped Verify probe exposed a source gap: a valid joined
`verified_readonly` receipt was observed, but stopped recovery returned
`retry_ready` with reason `no_publication_effect` and no report. The native
worker had acknowledged `verifying`, hashed the publication, built a bounded
preparation receipt and delivered it without persisting a
`VerificationReport` or merging the verification catalog.

The candidate now adds an original-issuer verification guard. It samples the
target verification-catalog version before merge, hashes outside the target
commit range, rebuilds the report and catalog, and enters the target commit
range only to recheck the sample and write both artifacts. A changed version
returns `resample` and the stale attempt writes neither artifact. Prepared
effect delivery follows report/catalog persistence.

Stopped recovery now adopts a Verify effect only when the original receipt,
exact run report and matching catalog entry agree. Missing, stale or
contradictory evidence is an explicit hold. A completed Verify recovery is
classified from the report exit code rather than being forced to failed merely
because it is not Sync. The focused local regressions cover exact adoption,
missing report/catalog holds, contradictory catalog holds, guard sample/replay
rejection and terminal report classification.

The final source candidate also binds the recovery IPC report branch explicitly,
so a Verification report cannot be decoded as a smaller Run report. Controller
adoption now re-reads the original preparation receipt and Verify plan and checks
the report's unique byte/object counts, finding count and findings digest against
that receipt before accepting a completed effect. A real private-socket fixture
exercises sample, concurrent-version resample, fresh commit, and replay refusal
through `JobServer`; a separate regression covers a lost prepared delivery/ack
with exact complete recovery. The earlier stopped-Verify probe was rerun with the
current source and now reports `Disposition: complete; reason:
verified_readonly_report_catalog` instead of the former `retry_ready` result.

Focused validation passed 45 tests in
`tests/unit/test_scoped_workspace.py`, `tests/unit/test_scoped_publication.py`
and `tests/unit/test_job_effect_admission.py`. Ruff format/check and Pyrefly
passed on the changed source. The documentation alignment check passed 247 human
documents and 45 helpers.

These source results do not establish installed acceptance. The NFS
publication/maintenance, concurrency, crash-recovery and consumer-copy
procedures remain blocked until the protected creator can create and access its
own child on both designated exports.

## December 4 source gate and review

The first strict run passed lock, wire drift, formatting, lint, types and
documentation alignment. During pytest the root filesystem exhausted its free
space and inodes. The run was interrupted and its log was retained with
SHA-256 `539ad69b8f65312c36458d635bed2577c85a3b46dc19fa1614d2f150a9d404bf`.
Removing the two identified, stopped local pytest trees restored space. The
second strict run reached 46% of pytest without failures and was interrupted
once review found a source change was needed. Its log SHA-256 is
`04fd0001422adfad7ad41e774bf40c5bfc83e66322ffebd8c0ce251b50eb0e07`.

The Verify guard now drops the reconciled attempt's replay and sample records
while preserving the target catalog version. The regression reproduced the
retained sample before the fix. The controller also requires the canonical
report path for the report's start time and run ID. The recovery regression
now uses a validated `TargetVerificationIntent` through the controller's
acceptance check and rejects a nonempty, mismatched report path. The two
targeted regressions, Ruff and Pyrefly passed after these changes. The same
three focused suites then passed all 45 tests in 152.03 seconds with pytest's
temporary directory on `/home`.

The final strict run uses a fresh short pytest base directory on `/home` and
keeps `/var/tmp` for the gate's other temporary files. The local candidate
stays on `cnc-005-publication-maintenance-2026-12-03` pending the two acceptance
gates. Commit and push follow installed acceptance.

## December 4 protected creator retry

After reporting a NAS group membership change, the operator authorized one
additional protected attempt on test-3 and test-4. Plan `83ded8863d06`
selected those exports in order in `nas-lab-tank-test-shared` version 1.
The creator ran as effective UID/GID `1000:1000`. PIDs 237632 and 239812
each returned 0 from `mkdirat`. Both children initialized and passed validation.
The closure records ordinary control and archive withdrawal and closure of
all known native descriptors. Its SHA-256 is
`959447cefa90609fee3f4dd902eb83e38ce46611f84404b9f5e72e1cefbf39f7`.

| Input | SHA-256 |
| --- | --- |
| Plan | `786a88dd5d82326315212a0f6d8373a0d83a9a7005b89e7fa3ffa41a3c0cc6e9` |
| Program | `7805395bd8855e48c58794cfb27709d042966b81a7b4f8133ab8362d91cf58a5` |
| Fixture payload | `8a41068b889f7440b525a981d811e59e345f9c44f5ff68f7bbf224a5754e5240` |

Independent child mounts from client `192.168.10.90` to server `192.168.10.4`
showed owners `3001:3002`. Client UID/GID `1000:1000` read both sentinels.
Test-3 UUID `8d5d655b-718e-4190-86ac-8c1a6c3f91d5` and test-4 UUID
`b3b88f77-ab40-4262-be00-88ad7de59576` matched the closure, as did both
sentinel hashes. After ordinary unmount both inspection paths were absent
from the mount table. The installed workload still requires a separate
disposable native enrollment for the candidate.

## December 4 read-only NAS audit and first installed startup

The operator authorized use of the NAS self-signed certificate for the audit.
The TrueNAS 25.10.8 JSON-RPC session used the pinned leaf for that connection.
Both shares were enabled and writable for `192.168.10.90`, with Mapall
`hfcache-sync:hfcache-archive`. Both dataset roots were owned by `3001:3002`
with owner write and group and other search. This agrees with the successful
protected creator attempts. The NAS `tyler` supplementary-group updates
preceded those attempts. The limited audit history leaves the earlier
`EACCES` cause undetermined because current Mapall selects a different
server-side identity.

Case `7773a565f481` cold-qualified the writer, verifier, and independent
read-only observer against tree `4a835a7492e27e7e769cb752c4d803f07fbe7acf`
and capsule `76daaacf2753a6035e29ca547d4d12a144416111bdecc9143a7609758a661863`.
The independent holder acquired the run-owned test-3 child. Startup stopped
before provider registration or job admission. The first confinement receipt
listed 22 paths against the issuer's 16-artifact limit. An independent ELF
scan also reproduced the broker's refusal on Tcl/Tk shared objects carrying
absolute `/tools/deps/lib` search paths from the pinned Python distribution.
The original holder completed ordinary withdrawal and recorded physical
absence in receipt `eb44bb8e96032f39687b7ccac5294d3e9cb02db28cd43f42e1907199356ad440`.
The protected test-3 and test-4 children remain available for a separate
installed case. No Sync, Verify or competing maintenance ran in this case.

## December 4 installed provider continuation

Case `2e8827fdfd3e` cold-qualified the writer, verifier and observer with
capsule `c414b9a9ba3e217ab2e80056e3052377caff9e1252230fd1393ad69dd223385e`
from candidate tree `25a15efe1195789ef2e8b9ac00f915d600dd6f43`. The live
issuer registered with the broker. The original test-3 target passed
installed validation and acknowledged lease closure. Its stopped ACK
evidence SHA-256 is `314d1ea7fba5347586f437ba6995f9f787883973a64a7ba93f1839c72dbfe727`.

The broker mounted the run-owned test-4 child and retained its root pin
under the original realization `d79d3a0e3ba14842b85edb563114a31b`. It
retired the mount helper and then reported
`ordinary-validation-launch-unverified` before starting a validation payload.
The API observer reached its deadline. A subsequent GET of the same operation
still returned `running`, its original owner still held mount ID `1969`, and
the selected SQLite store contained zero admitted jobs. The original broker,
issuer, mount and lease remain in custody. No retry or cleanup command was
issued for this operation.

The operation's immutable possible-effect journal SHA-256 is
`9f4705871d52714b3eaad8dc01e69ec7a0edb2c8ef585cd50ccc0af22f994c6f`.
A read-only reconstruction of the validation manifest from the retained
admission and current mount ID passed the installed codec. This checks the
manifest shape only. The failed live qualification check remains undetermined.

The independently run packaging suite `uv run --locked --extra server
--extra mcp pytest -q tests/unit/test_native_provider_packaging.py` passed
30 tests. It includes the headless native runtime packaging regression. The
log SHA-256 is `4e733e4b1a81302b7c2c673364e7339b4611b75ea8b3ce10c0d7f5fb886894bc`.

## December 4 operator-requested pause

The staged candidate tree at pause is `6bdf5604f3ea254196fc3357f30be8498942787d`
on `cnc-005-publication-maintenance-2026-12-03`. This pause entry and the
selector update are unstaged to preserve that staged identity. No commit or
push occurred.

The queued `scripts/check.sh --require-web --with-build` for that candidate was
terminated before launch (exit 143). Its tree marker is in
`/home/tyler/c5exact.CBbb0roa/tree`. The earlier gate labeled
`4a835a7492e27e7e769cb752c4d803f07fbe7acf` was interrupted. Its log records
19,607 passing tests and a timeout waiting for `cancel-accepted.json` in
`tests/unit/test_job_recovery.py::test_actual_joined_partial_job_can_cancel_between_attempts_with_daemon_alive`.
The partial log is `/home/tyler/c5f.YVShG0D4/strict.log` with SHA-256
`b2190e3feaa2012331a6d329579cb44f19ca577e3b41f040e68081369a1ed67f`.
Reproduce that failure with the resumed candidate before the final gate.

The disposable test Hub was stopped. Test-3 passed installed validation.
Test-4 remains at `ordinary-validation-launch-unverified`, with mount ID
`1969` and the original provider process still present at pause. Last
observed job admission count was zero. Preserve the original provider, API,
mount, and lease so the original owner can reconcile the operation. Preserve
the separate test-2 mount and lock. Both installed acceptance and the final
source gate remain pending.

## December 4 resumed diagnosis

The case-local Unix API still reports the original test-4 realization as
`running`, with no observation or completion. The provider journal ends at
the possible-mount-effect record and the original live provider retains mount
ID `1969`. The payload directory has its ordinary helper input and no test-4
validator input. The installed broker exposes read-only observation of this
original operation, with no supported retry or ordinary unmount while it
remains held. Preserve the original provider and issuer for reconciliation.

The earlier source-gate cancellation timeout was traced to the retained
fixture controller log. The controller read `cancel-request.json` after its
name appeared but before the test finished writing its JSON. The same test
passed in isolation on the resumed candidate. Both directions of that fixture
handoff now publish complete JSON by same-directory rename.

The source gate for intermediate tree
`92a10b75162962a563a56d4cb82f9e5d1a708796` passed contract export, formatting,
lint, type checking, and documentation alignment. It was interrupted during
pytest when the focused run showed an incorrect terminal-tail fixture
assertion. The strict-run log SHA-256 is
`7243052299d0d893fc3fb23ba471cd8023c15e173c497ba31d2ba10ad06a6021`.
The corrected fixture now reaches its injected launch failure after checking
that a different terminal receipt cannot acquire mounted custody. The broker
reports uncertain launch as a hold and logs the operation and bounded source
location without printing protected inputs.

The original test-4 provider still has both aliases of the mounted root on
mount ID `1969` and the original exclusive flock. This verifies live custody
independently of the API observer's deadline. The source change applies to
future installed artifacts. The earlier case still lacks a qualified
original-owner withdrawal or continuation, and has no installed workload
acceptance.

## December 5 native Verify negotiation and gate resumption

Review of the worker-to-controller path found an ordering error in the
previous candidate. The worker requested its first verification-catalog sample
before final prepared delivery, while the controller already required the
receipt in SQLite. The direct controller regression now starts with an empty
prepared ledger and refuses premature final delivery. It failed on the previous
candidate.

The original issuer now records the joined Verify receipt when it issues the
first catalog sample. The receipt is bound to the original worker, intent,
enrollment, plan and joined leaf. The final prepared acknowledgement requires
the original commit guard's applied confirmation and the same receipt. The
regression passes and covers altered receipt, stale sample and replay refusal.

The strict gate on tree `bc001e61528090fb16098d0041047b5ce733e64b` reached
15,058 passing tests before it was intentionally interrupted for this source
correction. That partial run is retained with log SHA-256
`893b57b950373854e60f3ec70bb59a9b7251f64aabd4bc6f0e31a889e3696dd2`.
The previous run on the same tree completed 19,717 tests and failed four
rootless issuer cases at Unix-socket creation because the temporary paths
exceeded the socket address limit. A separate short-path rerun passed all
48 rootless issuer tests. Run the next strict gate with a short, owned
pytest base path.

A GET of the original realization `d79d3a0e3ba14842b85edb563114a31b`
still returned `running`. Independent host and provider mount-table checks
both returned NFS mount ID `1969`. The original provider PID `376303`
still held the exclusive flock. Its owner still needs a qualified
continuation or ordinary withdrawal before this fixture can be reused for
installed acceptance.

The focused run passed 72 tests. It used a short, owned pytest base directory
on `/home` and retained log SHA-256
`ec46b4f2567a9f185eec7bd20f1be3527609c41d9718c4d332c7731cd6d7d980`.

```bash
uv run --locked --extra server --extra mcp pytest -q \
  tests/unit/test_scoped_workspace.py tests/unit/test_scoped_publication.py \
  tests/unit/test_job_effect_admission.py tests/unit/test_job_capacity.py \
  tests/unit/test_storage_provider_helper_ordinary_effect_release.py
```

The staged candidate tree is `705bc527705888fce8f734078658f51215ed969d`.
`uv --offline build --wheel` produced wheel SHA-256
`0ad3e1da37e4bbdaa1ba7e84017940dc956103823e59fd041ad00e13e0dbc1d2`.
`scripts/build-native-provider-capsule.py` produced capsule
`5103eef13320f0380ee6e62ee9a59d0f8d241dfc52846fd52373fc7ea22fc2eb`
from the pinned Python archive, OS loader reference and offline wheelhouse.
The capsule's interpreter imported the broker, worker bootstrap and both
Verify admission modules. Their bytes matched the wheel and source.
This was a local artifact check.

`scripts/check.sh --require-web --with-build` is running on that staged
tree. Lock, wire drift, Ruff, Pyrefly and documentation alignment passed.
The remaining gate log is `/home/tyler/c5g.UgfAuI/strict.log`. These appended
execution notes are unstaged to preserve the recorded candidate identity.
Installed Sync, Verify, maintenance, recovery and consumer-copy scenarios
remain pending. The dedicated branch has no CNC-005 commit or push.

## December 5 focused regression and custody recheck

The staged candidate remains `705bc527705888fce8f734078658f51215ed969d`.
GitHub `wtcross/hfcache` advertised main at
`d3b91e84f6bcc8ceb989a98ce7625cdca68c5dce`, the dedicated branch's base.
The dedicated branch had no remote ref.

This focused run passed 159 tests in 112.95 seconds. Its log SHA-256 is
`0491bbb963894e9a16089cde0cf42fa5921b720b99554ae55e550d50f8dab1bb`.
The run covers the process and kernel conflict checks, a lost acknowledgement
while the commit range is held, cancellation between attempts, and the
publication crash, retention and purge cases.

```bash
uv run --locked --extra server --extra mcp pytest -q \
  --basetemp=/home/tyler/c5s.N7HV6f/p \
  tests/unit/test_archive_scope.py \
  tests/unit/test_scoped_publication.py::test_original_socket_and_sql_guard_retains_the_kernel_range_on_lost_ack \
  tests/unit/test_job_recovery.py::test_actual_joined_partial_job_can_cancel_between_attempts_with_daemon_alive \
  tests/unit/test_crash_injection.py tests/unit/test_retention.py tests/unit/test_purge.py
```

The live disposable API again reported realization
`d79d3a0e3ba14842b85edb563114a31b` as `running`, with neither observation
nor completion. Host and provider mount tables independently reported ID
`1969` for test-4, and provider PID `376303` retained both mounted-root
descriptors and the exclusive original flock. Its mount used client
`192.168.10.90` and server `192.168.10.4`.

The installed case has the ordinary target realization hold. The approved
wrong-UUID cleanup requires the joined validator's exact refusal, and the
retained case has no validator input or outcome. Decision 181's pre-Library
recovery requires the old protected fixture plan, native helper evidence and
original controller scope. The provider hold requires a qualified recovery
or ordinary continuation that binds this realization and its live owner.
The original refusal's exact predicate remains unknown. Preserve the case
and the separate test-2 custody. The strict source gate and installed
workload acceptance remain separate.

The held case's adopted test-3 mount is also still resident at ID `1793`.
The draft successor case `03abc079b0fc` is local preparation for the same
fixture UUIDs. It has no installed case, reserved holder or mount and was
left offline. The host kernel journal had no entries in the observed
validation-launch failure window. These observations provide neither a
validator result nor a terminal custody disposition.

## December 5 concurrent Sync preflight

Two deterministic journal-ordering cases reproduced a refusal in
`begin_scoped_run` when an unrelated writer joined immediately before or after
the journal scan. The unfixed candidate failed both cases and passed all
three refusal cases. The baseline log SHA-256 is
`e5c8bc2f5c9632ddefc7091b870ca99ff63337d8b9a83238bd1ba1097da9e93f`.

The writer now repeats the read-only scan if the original issuer's live
inventory changes, with a limit of three scans. A new inventory can account
for a journal only under the original request and target validation. The
cases cover both admission timings, an unexplained journal, a roster change
unrelated to that journal, and a changed target validation. Archive ownership
documents the bound and the refusal behavior. The change adds no archive
format or wire field.

On the isolated source copy, the following command passed 39 tests in
29.57 seconds. The log SHA-256 is
`f641d93ea50d28eede4578d00b6579d3ae75bdd7f191829995147bc5783247c6`.
Ruff, Pyrefly and documentation alignment passed. All three changed files
matched the files staged in the dedicated worktree byte for byte.

```bash
PYTHONPATH=src /home/tyler/Projects/hfcache-cnc005/.venv/bin/python -m pytest \
  -q --basetemp=/home/tyler/c5race.YQHCtJ/p \
  tests/unit/test_scoped_publication.py tests/unit/test_scoped_workspace.py \
  tests/unit/test_archive_scope.py
```

The strict gate for `705bc527705888fce8f734078658f51215ed969d` was
interrupted after 4,162 passing tests to apply this correction. Its log
SHA-256 is `9111798b114a0040d98ca05aa54cc6ce09b2fc1e7bdf9608a53e579b4771019a`.
The revised staged candidate is `52c40ca762396b3ef29b19466b9209dd3f6e6ca3`.
Its strict `scripts/check.sh --require-web --with-build` gate is running
at `/home/tyler/c5g.QoUoYP/strict.log`. Lock, browser contract, format, lint,
type and documentation checks passed before pytest.
The runner uses `PYTEST_ADDOPTS=--basetemp=/home/tyler/c5g.QoUoYP/p`,
the validation cache's Caddy and certutil binaries, and the worktree's
`web/.cache/ms-playwright` browser cache.

The revised `uv --offline build --wheel` output has SHA-256
`47de26158bc326c66f90c8799567290774ee4607306f31d2555010252767f52f`.
The sealed capsule built from that wheel and the original pinned inputs has
manifest SHA-256 `c9ddf15bacb1534a9a6ff53c2586bd0a9d9d9f7c3f472ff01e9c11995a400b17`.
Its isolated interpreter imported the corrected implementation, and the
packaged module matched the revised source bytes. Artifact evidence is in
`/home/tyler/c5art.KSyJNA`. These are local checks.

Independent host checks again found test-3 mount `1793` and test-4 mount
`1969`. The original test-4 provider retained the mounted root descriptions
and both aliases of the exclusive archive flock. The protected fixture
procedure requires an export parent disjoint from existing resident mounts.
The installed workload therefore still awaits a qualified disposition of the
original realization. No new installed case, commit or push was made.

## December 5 offline installed workload driver

The offline successor draft's job driver now requires the digest of the
rendered Root-owned case API helper. The draft helper still needs the UID
returned by actual reservation before it can be installed. The driver binds
Verify to the completed Sync's exact SHA, current publication ID, archive UUID
and target specification. Its cancellation route checks the admitted Sync's
original target and running state before sending the keyed request. Separate
reads expose the Sync and Verify job outcomes.

The driver SHA-256 is
`85f499700fa84057a8313fede1521b0c3f769fb702abd6d375a31381ae5e2366`.
A local contract check exercised the candidate Verify and cancellation models
and refused a foreign archive, a queued cancellation and a changed target
specification before submission. Its log SHA-256 is
`9fd624945f3facbd17f5940edd73c9234bb22d224d9353a9df597aba9c766280`.
Stock isolated Python 3.12 also parsed the driver and displayed its CLI.
No call from this draft reached an API, worker or NFS export. The staged
candidate and its running strict gate are unchanged.

## December 5 independent consumer-copy rehearsal

The offline successor draft can now capture the exact target-qualified
publication locator after the original Verify succeeds. It compares that
locator with the archived Sync placement, publication identity and digest.
The independent consumer driver requires a qualified published-only
read-only projection of test-3 or test-4 and a fresh local destination.
It invokes the repository's existing `examples/copy-revision.py`, then
independently compares both intended references, the manifest bytes and the
copied file path, size and SHA-256 against the fixture Hub receipt. It
rechecks the reference and manifest bytes and the mount identity before
emitting evidence. The client mount flags record the projection and do not
establish a server export policy.

The local rehearsal copied both synthetic targets' actual fixture Hub
payloads using the independent consumer process. It rejected a changed
per-SHA reference for each target before making a copy. The live-mount
entry point also refused both local directories as NFS mount projections.
The rehearsal log SHA-256 is
`e91bf7c93724ccccba69fd7583ac8b16d0e22fa79e8abac7eae56bf3ea0fde15`.
The existing `pytest -q tests/unit/test_copy_revision_example.py` suite
also passed all 13 tests on the dedicated worktree. Its log SHA-256 is
`ba66eab5bd319e830c510ba01e5aaf973a8918071828f98875ef0249a72b5272`.

The draft inputs remain under `/home/tyler/cnc005-case2.2_wy9tfk`.
Their SHA-256 identities at this check are:

| Draft file | SHA-256 |
| --- | --- |
| `case-api.py` | `e6c4334409727c1cf3593a7a59df600e8c45171cc333e25ed4b7d9a17d9148f6` |
| `case-jobs.py` | `e68b49bb1ab91d452741ab123b2aed3f7ba899cede33c4ae585495f9f8bbdc95` |
| `case-consumer.py` | `984cbaf327a5ac896a9dd1ddd759959bc954a9175d472c42578e2a55da4e0bfb` |

The original installed test-4 holder still has mount `1969`, its root aliases
and exclusive flock. The draft has yet to contact either real target, and the
installed consumer copies remain pending. The strict gate continues on the
same staged tree `52c40ca762396b3ef29b19466b9209dd3f6e6ca3`.

## December 5 concurrency evidence rehearsal

The offline case now joins the fixture Hub's monotonic payload write
intervals to two exact Sync admission records and requires a positive
intersection. The same-target mode requires the same target and archive UUID.
The two-target mode requires both fixture archive UUIDs. A loopback TLS
rehearsal transferred both complete payloads and observed 12.451 seconds
of overlapping writes. Synthetic admission records exercised both modes.
Serial intervals and a mismatched origin PID were refused. The log SHA-256
is `085d472fe2db97a99bae4504453304fb8c8989bbdf72e881aca6e7a68f1d7c90`.

A separate offline reader joins the original issuer's case-lock trace to
the expected repository and target byte ranges. Its first complete commit
window for each traced writer uses the earlier repository grant on that
descriptor. Each window uses the successful lock return and unlock entry.
The local rehearsal ran the repository's actual OFD range implementation on
two descriptions, observed a refused contender, and measured separate
30.154 ms and 29.392 ms windows. The capture and replay log SHA-256 values
are `fb8ee12e00c2bb6164df97adfb9e48a18c5053c2e8eeaf2f97b7c3f2256c9009`
and `e74455083accc240700132debed564e51343c3ca8e4ae3f7643ff055daa8c024`.
The replay refused a missing unlock and a repository grant recorded only
after the purported reference commit.

For a future installed observation, qualify the original disposable issuer
and exact lock inode before starting the capture. Capture the new case
from before the two writer allocations through the actual commit
acknowledgements. Use the installed tracer's `-ff -qq
--absolute-timestamps=unix,ns --syscall-times=ns -y -e trace=fcntl` options
with the qualified lock path filter and preserve the original per-thread
outputs. Join the trace to the original admission receipts and verify the
published references independently. The old held provider was observed
through its mount table and descriptor metadata.

The draft files under `/home/tyler/cnc005-case2.2_wy9tfk` have these
SHA-256 identities:

| Draft file | SHA-256 |
| --- | --- |
| `case-overlap.py` | `fd9f8aa94484cde457e611f9003d6dff9a98bbbf2a0276fd3c53bb142c7539b8` |
| `case-reference-locks.py` | `d36da390ad8d025f9f6c21b440447c884f8f75aacb8b0ae4ec1a6284873a8904` |

The measurements above are local rehearsal results. The strict gate still
uses tree `52c40ca762396b3ef29b19466b9209dd3f6e6ca3`. Installed overlap and
commit measurements remain pending while the original test-4 provider has
mount `1969` and its exclusive lease.

## December 5 sealed-artifact maintenance contention

The candidate capsule interpreter for
`c9ddf15bacb1534a9a6ff53c2586bd0a9d9d9f7c3f472ff01e9c11995a400b17`
ran the actual `CommandServices.prune`, `purge` and `repair` entries and
an exact cache collection beneath the same `preflight.guarded` entry. Two
local roots used the approved fixtures' distinct archive UUIDs, with the same
held local lock and an independent process for each root. The test denied
network access at the contender process. The first setup was refused by
configuration validation because the loopback URL used HTTP. The corrected
setup used the required HTTPS scheme and left credentials disabled.

All eight attempts returned `HFMNT010` for the original local lock. The
rehearsal checked complete local fixture path, inode and byte-digest equality
before and after. An independent contender still found the original lock held
after the commands, and could acquire it after the holder closed its file
description. The capsule's source import was checked against its sealed
location. The local capsule log SHA-256 is
`58a1f0ebf0661efe593542f56e1afa6489fb4679287e75891d4166e84924ba56`.

The following existing suites passed 12 tests in 29.83 seconds, including
actual request-to-maintenance paths and the owner that holds exclusion through
cache reclamation. The log SHA-256 is
`c6c420a8ee9244dacde8ef07aa8b727f635974844a94a6d3f16b9fcb8f4c0fc7`.

```bash
.venv/bin/python -m pytest -q --basetemp=/home/tyler/c5mc.oCJbF4/p \
  tests/unit/test_api_maintenance.py tests/unit/test_serial_effect_ownership.py
```

The original test-3 and test-4 mounts still appeared at `1793` and `1969`.
The original test-4 broker retained the exclusive lease. Its API still
reported a running realization with no observation and an empty job list.
This rehearsal used only synthetic data. Installed contention, interruption
and recovery remain pending. The revised candidate's strict gate continues
independently.

## December 5 sealed-artifact crash and recovery regression

The candidate capsule
`c9ddf15bacb1534a9a6ff53c2586bd0a9d9d9f7c3f472ff01e9c11995a400b17`
supplied the imported modules for the isolated local crash and recovery run.
All 16 tests passed in 189.40 seconds. The focused log is
`/home/tyler/c5cr.wanu4z/focused.log` with SHA-256
`b393be3c847f2fc57bbfe430784cce86198d36925456aa40b32a7934eadbcc98`.
The result applies to the capsule from staged candidate
`52c40ca762396b3ef29b19466b9209dd3f6e6ca3`. Installed NFS recovery remains
pending. The task record update is unstaged while the strict gate runs on
the recorded candidate.

The retained pytest node list is
`/home/tyler/c5cr.wanu4z/tree/.pytest_cache/v/cache/nodeids`. It covers five
publication crash checkpoints, cancellation during transfer and after
commit, loss of the guarded commit acknowledgement, both routes for lost
committed claim grants, and six Verify report/catalog recovery cases. The
exit record is `0`.

A byte comparison of the candidate's `git archive` output, the wheel and
the capsule's installed package matched all 433 tracked `src/hfcache`
files. The wheel contained the same package inventory and matched the
recorded SHA-256. `git diff --cached --check` and `git diff --check` passed.

The original provider is active and its two root descriptors still point
to test-4 mount `1969`. Both lock descriptors report the original exclusive
flock. The case-local payload directory still contains the original
checkpoint inputs and the test-4 ordinary helper input, with no test-4
validator input. The original test-3 mount is still present at `1793`.
The checks made no provider or mount changes. The first installed step
remains a qualified disposition by the original test-4 owner.

## December 5 selected-API maintenance probe

The selected SQL API refuses fresh v1 prune, purge and repair requests
before maintenance dispatch. During installed concurrency the refusal
probe will submit each normal route for a case-owned selector while the
original Sync is still running on its exact target. It records the request
before sending, retains the raw response and keyed lookup, and requires
`503/HFAPI009` with no intent-closure header and no legacy receipt. An
unexpected admission or lost response parks that key for observation.
This tests the API's admission boundary. The same-lock maintenance check,
including cache collection, still needs installed evidence independently.

The existing selected API cases passed for both Basic and bearer credentials
(6 passed, 41 deselected). They check that no legacy receipt, helper call or
archive change occurred for these routes. The log SHA-256 is
`c471fe4d8f2dbbd1cbfa35ebe332b07f1e53bd979acdda98764a539f16e35dd4`.

```bash
.venv/bin/python -m pytest -q --basetemp=/home/tyler/c5mp.Ol7ehW/p \
  tests/unit/test_authority_compatibility_api.py \
  -k 'selected_legacy_new_key and (prunes or purges or repairs)'
```

The draft accepted the expected refusal on both synthetic targets. It
rejected stopped or foreign jobs before submission and retained an unexpected
admission ID or unanswered request without resending it. The owned Unix socket
rehearsal checked peer credentials, keyed requests and response preservation.
The logs are `/home/tyler/c5mp.Ol7ehW/draft.log` (SHA-256
`c9515181c056aa402673ca2218e4073a725e292ea0c0e199f7908fae7f993790`) and
`/home/tyler/c5mp.Ol7ehW/socket.log` (SHA-256
`d46e963fefcb9b5f2b41f4bce8bbe391d864abdb1180450a237c4c288dff82e4`).
The updated files in `/home/tyler/cnc005-case2.2_wy9tfk` are
`case-api.py` (SHA-256
`af76f4e8106ccbbb9fc96cade19e5e3e5c707b2bff9a1966ed117557887b393c`) and
`case-jobs.py` (SHA-256
`6f1f73002b0bf0002f690b18733114db099fcaabd13b91ddb7aad3cce611db18`).
The protected host qualification and actual NFS workload are still pending.

## December 5 named issuer capsule for the successor draft

The unreserved case `03abc079b0fc` now points to candidate tree
`52c40ca762396b3ef29b19466b9209dd3f6e6ca3`. Its named issuer manifest
SHA-256 is `cc344133639b90f10507d97484403afb1c59dac69ae7c788eed35cac93296fa0`.
The named capsule adds the existing pinned issuer launcher to the candidate
capsule `c9ddf15bacb1534a9a6ff53c2586bd0a9d9d9f7c3f472ff01e9c11995a400b17`.
All 6,315 entries matched their manifest, including file types, modes, sizes
and hashes. The interpreter loaded the controller, worker bootstrap, issuer
fixture and Sync module from the named capsule and matched the candidate
package bytes. The draft still binds the same two creator-verified archive
UUIDs and policy digest.

The previous named capsule remains in the offline draft. The package
verification log is `/home/tyler/c5ni.ohbQI0/verified.log` (SHA-256
`2b251b82d7ecf58434dfa428770ad4e54b2e113247d3ecfe27d98cd76e95c54e`).
The isolated import log is `/home/tyler/c5ni.ohbQI0/imports.log` (SHA-256
`651cf4688d7bc761433e7758df4e75f68ba3b9decf89639da7f651136680b019`).
No reservation, protected service or mount was created for the successor.
Its reservation must use the live mount identities after the original
provider's disposition. The older reservation template's exception for an
unrelated resident mount does not apply to the held test-4 fixture.

## December 5 named-capsule publication ordering

The named capsule
`cc344133639b90f10507d97484403afb1c59dac69ae7c788eed35cac93296fa0` passed
13 focused tests for candidate `52c40ca762396b3ef29b19466b9209dd3f6e6ca3`.
The SQL controller refused the older request's pointer acknowledgement on
the same archive and allowed it on the independent target. The filesystem
cases checked lost resolution acknowledgement, exact current and manifest
inputs, publication conflicts, retained generation ambiguity after purge,
and stale Verify pins. They used local fixtures.

The first run passed 11 cases. Two child fixtures could not import the
development-only pytest package. The rerun exposed that package to the
children and independently checked the child's product import. All 239
imported product modules in the runner came from the sealed named capsule.
The first log SHA-256 is
`a8595a12d40985a3631c10af9c60134dd8bd223b084790788d031c0ec63c6280`.
The rerun log is `/home/tyler/c5pub.3iw0p1/named-publication-rerun.log`
(SHA-256 `58644721a249025e6bca1d7b6382afe49e71a89b5ad2fab0c3a32c0780373000`).
The exact test selection and isolation setup are in
`/home/tyler/c5pub.3iw0p1/run-packaged-publication.py` (SHA-256
`67d34b22757dd68b88f592aa7507ff7f9e08714db0d0df43563e0bf0035251fe`).

The original case API still returned `running` for test-4 operation
`d79d3a0e3ba14842b85edb563114a31b`, with no observation or completion and
zero admitted jobs. The read-only observation log SHA-256 is
`df9ee32d27fa81603d09f7d0e5416faf9457fec0ab70dc437d9b8dc5aefc74ec`.

## December 5 independent installed-wheel smoke tests

The `git archive` snapshot of staged tree
`52c40ca762396b3ef29b19466b9209dd3f6e6ca3` passed the wheel and installed
private Unix socket suites (14 passed in 90.26 seconds). These tests installed
into fresh local environments and exercised the CLI against the owned
synthetic server. Both independently rebuilt wheels matched the capsule's
input SHA-256 `47de26158bc326c66f90c8799567290774ee4607306f31d2555010252767f52f`.
The smoke-test source distribution SHA-256 is
`06d5c45515605ec30e49c57d609ccc3a3cfe25b5cc765bf36a1a91b3adf8cf66`.

```bash
cd /home/tyler/c5b.3mNhP8/tree
UV_OFFLINE=1 PYTHONPATH=/home/tyler/c5b.3mNhP8/tree/src \
  /home/tyler/Projects/hfcache-cnc005/.venv/bin/python -m pytest -q -m build \
  --basetemp=/home/tyler/c5b.3mNhP8/p \
  tests/system/test_wheel_smoke.py tests/unit/test_cli_installed_socket.py
```

The log `/home/tyler/c5b.3mNhP8/installed-cli.log` has SHA-256
`b11b3cac9e6124bff9b52f96bb6488e099353f9996cef5258a198a1f43c80564`.
The full strict source gate and installed NFS acceptance remain pending.

## December 5 same-target Sync and Verify overlap probe

The offline case now emits a first-payload-write receipt from the fixture Hub.
During installed acceptance, wait for that receipt before submitting a
fresh Verify for a previously published fixture repository on the same
target. The job driver records its start time before submitting and observes
the first positive `verification_read_bytes` from the exact verifier attempt.
The two witnesses must have the same boot and time namespace. The final
Hub trace must enclose the whole interval from Verify submission through
the positive read observation. This bounds when actual Verify reads
occurred during the Sync transfer. The normal Verify outcome and the
independent consumer copy are still required.

The loopback rehearsal transferred and hashed 4,550,108 bytes each. The
TLS payload write interval was 12.476 seconds. It enclosed the approximately
6 ms local Verify observation interval on both synthetic target scopes.
The rehearsal refused a non-fresh job, changed publication, foreign archive,
late read observation, different clock and zero measured bytes. The first
harness read the wrong name for the packaged digest field and stopped
before comparison (log SHA-256
`409615c87889f8d1f06a305c9d66efb761f6ab8009cd1278a8574d0523a8cf3f`).
The corrected run is `/home/tyler/c5vp.hC7sWz/overlap-rerun.log`
(SHA-256 `3211544e1f5d3bb9061f86915418caec1d05ec2527fdea65c9bd18b785c82ccd`).
The job API was a fixture in this rehearsal. The TLS writes and packaged
SHA-256 read used a real socket and file.

The updated offline driver hashes are:

| File | SHA-256 |
| --- | --- |
| `case-jobs.py` | `8f38c0fa3ace40b9c30efd424cc996f63f58b3f40b907317ea12af9509b56972` |
| `case-overlap.py` | `c05392c190de8b4564029f7dc0e0994320906c568291157331823aaa21bb3d2e` |
| `hub-origin.py` | `53e6d63e13d6fa2e9887290424a52baa8856baf2776a7e0b45c588482e0fb5ed` |

Staged tree `52c40ca762396b3ef29b19466b9209dd3f6e6ca3` remains under the
strict gate. The original test-4 provider still owns mount `1969` and the
exclusive archive lock. Installed overlap remains pending.

## December 5 browser recovery source fixture

The owned browser recovery fixture passed at both the root URL and
`/management` from the exact staged snapshot
`52c40ca762396b3ef29b19466b9209dd3f6e6ca3`. Each profile used the built
UI, Caddy, API, SQLite and a real fixture worker to check cancellation,
failed-item retry pins and disabled schedule intent. The fixture verified
removal of its short runtime directory. This is a source check.

```bash
cd /home/tyler/c5b.3mNhP8/tree
pnpm --dir web install --offline --frozen-lockfile
PYTHONPATH=/home/tyler/c5b.3mNhP8/tree/src \
  /home/tyler/Projects/hfcache-cnc005/.venv/bin/python \
  scripts/check-web-job-recovery-fixture.py \
  --caddy /home/tyler/.cache/hfcache-validation/caddy-v2.11.9/caddy \
  --certutil /home/tyler/.cache/hfcache-validation/nss-tools/usr/bin/certutil \
  --browser-cache /home/tyler/Projects/hfcache-cnc005/web/.cache/ms-playwright \
  --runtime-parent /home/tyler/c5b.3mNhP8 --workspace .scratch/cnc005-browser-recovery
```

The browser fixture's `result.json` SHA-256 is
`ed1961d849a5677eae693d9aad3cdbd8b2001930cbd3e89da880e174f129f2bc`.
The command log `/home/tyler/c5b.3mNhP8/browser-recovery.log` has SHA-256
`eb7e3e849ab4341d60bc624ac0ce3ae76c8694190c20ade06e008ae0c293e93e`.
The full strict source gate continues separately. Installed NFS concurrency,
recovery and drain remain pending.

## December 5 browser job observation and database build

`scripts/check-web-job-observation-fixture.py` passed at `/` and
`/management` from the exact staged archive
`52c40ca762396b3ef29b19466b9209dd3f6e6ca3`. Both profiles followed the
same job through measured progress, the deliberate observation gap,
finite SSE and polling. The runner used the same Python environment,
Caddy, certutil, browser cache and runtime parent as the browser recovery
fixture, with `--workspace .scratch/cnc005-browser-observation`.
The command log `/home/tyler/c5b.3mNhP8/browser-observation.log` has SHA-256
`f741d9943d7ab1aaa8237eabd7be7ac04cf842771b4c41562b3b96000eaed96d`.
Its `result.json` has SHA-256
`da8f557f5c1f1f031ceebd05837a9aec89df2319029843a6448744c09fd8d58d`
and records both passes and removal of the short runtime.

The archive-only database UI invocation stopped at build provenance
because it had no Git metadata (log SHA-256
`2b282102d277fb3a94caffd1137a12d1632ba7d8187a58e6f250c4fb2b61c874`).
The rerun uses `/home/tyler/c5wb.VskudZ/tree`, detached at base
`d3b91e84f6bcc8ceb989a98ce7625cdca68c5dce` with the exact staged tree.
`uv --offline sync --locked --extra server --extra mcp` and
`pnpm --dir web install --offline --frozen-lockfile` both passed.
The production UI build completed there with manifest SHA-256
`9eaccf112ac3977e9b02c3f41f43ed725849cf83bcd531220bffdb559d532015`.
It records the dirty candidate against the detached base.

The full database fixture then reached its 180-second tool deadline in
the root browser profile. The retained fixture SQLite database records
the expected failed Sync, successful retry, queued and live cancellations,
and a separate `needs_attention` outcome. The root browser profile did not
finish. Its command log SHA-256 is
`ff17a9e44c14b392e05521d66b292a7e14a9d1acc40aa8580824d71af0c79f5e`.
Its `result.json` SHA-256 is
`f936780c6953a8088d792d0080e802471d2473fa349932e69793a9b6da6da2f8`.
The original failed profile and runtime evidence are preserved. The full
strict gate still needs a passing default database fixture.

The default and focused database fixtures use the same pinned Caddy,
certutil and browser cache as the preceding browser recovery check. They
run from the detached worktree with its own `.venv` and
`--runtime-parent /home/tyler/c5wb.VskudZ`. The default command is
`.venv/bin/python scripts/check-web-database-fixture.py` with
`--workspace .scratch/cnc005-browser-database`. The independent focused
invocation adds `--qualified-actions` and uses
`--workspace .scratch/cnc005-browser-qualified-actions`. Both are source
checks.

The focused two-target action profile passed in 1.6 minutes and verified
removal of its short runtime. The command log SHA-256 is
`0654f4f92803d579a85df56bd6d4716228e62f9ffaf1ce7df7cd634bad994834`.
The `result.json` SHA-256 is
`f9dcac1fda0d6c871138165e8754c710fbcbd632f808308f6b3e91b13c69f95a`.
The focused result leaves the full default database fixture pending.

## December 5 interrupted-job outcome capture

The offline job driver can now preserve the exact original Sync or Verify
job's aggregate outcome and retained history with `outcome` or
`verify-outcome`. The reads bind the job ID, request, target, archive UUID,
storage spec digest and event sequence. A terminal cancellation or recovered
completion retains the original result availability and attempt provenance.
A `needs_attention` observation retains the unresolved decision with its
original attempt and without a completion timestamp. The collector checks
that the job's detail stayed identical across the aggregate and history
reads before recording either.

The local contract rehearsal covered both fixture target scopes and both
commands. It preserved terminal and held outcomes and refused a still-running
job, a changing event sequence, a completed timestamp on a hold, a foreign
storage spec and a foreign history event. The log is
`/home/tyler/c5out.vlxuLg/draft-outcomes.log` (SHA-256
`d350eff2336ffafb8ebc3b404e1d25c60ff31ca4b26d62478b481dc750dfe904`).
The current `case-jobs.py` SHA-256 is
`46b772b833b2e97dd08d0d54b9505e90b71b93fe61ab61c758b009310e2b3a18`.
These observations used synthetic API responses. Installed interruption,
original attempt retirement and physical postchecks remain pending.

## December 5 independent mount absence probe

The offline `case-mount-postcheck.py` reads kernel mount tables after an
ordinary case withdrawal. It checks the original fixture in the host
view and the managed fixture in both the host and original provider
views. The managed check takes the commissioned target ID, provider PID
and process birth from the original case evidence. Both checks bind the
case boot and selected capsule. They refuse a resident mount, alias, parent
export or nested projection of the same fixture. The ordinary operation and
drain receipts remain separate evidence.

The rehearsal detected the preserved test-3 and test-4 mounts through their
exact NFS sources even though the offline successor uses different local
mountpoints. The login process, host PID 1 and original provider had the
same mount namespace at the check. The probe refused IDs `1793` and `1969`.
Synthetic cases covered aliases, parent exports, nested mounts, unrelated
test-2 and sibling mounts, and a changed birth or foreign provider unit.
The unused local view returned absence. No archive paths were opened.

The draft helper SHA-256 is
`740b6103a1331de62929973519092863af5a8bc7393dc5a2d0c912ef21dfb114`.
The rehearsal log is `/home/tyler/c5post.Fnpr2g/mount-probe.log` (SHA-256
`93ee8f8e160715f212a01f078accd6099144dabd763bc88e722e9df7304aaa25`).
The original provider retains mount `1969` and the archive lock. Neither
of this case's installed ordinary withdrawals has occurred.

## December 5 locked wheel installation profiles

The independent wheel installation gate passed for base, server and
server-plus-MCP from the detached worktree's exact staged tree
`52c40ca762396b3ef29b19466b9209dd3f6e6ca3`. In fresh environments it checked
the optional imports, cold CLI imports, help and version, and the selected
server and MCP features. The rebuilt wheel SHA-256 was
`47de26158bc326c66f90c8799567290774ee4607306f31d2555010252767f52f`, matching
the wheel used for the protected candidate capsule.

```bash
cd /home/tyler/c5wb.VskudZ/tree
uv --offline build --wheel
TMPDIR=/home/tyler/c5ip.ZZtWvt UV_OFFLINE=1 \
  .venv/bin/python scripts/check-installations.py
```

The logs under `/home/tyler/c5ip.ZZtWvt` are `build.log` (SHA-256
`8409345aa417986ff3ab4b18503343cee67eab5aae8f907b951260a462c5c646`) and
`installations.log` (SHA-256
`cbeb08fb5909a93a759962f6a0f0c3206824974d5dd97c831d04baa97be692c5`).
The strict source gate is still running independently. Installed NFS
acceptance remains pending.

## December 5 web package source preflight

The detached worktree `/home/tyler/c5wb.VskudZ/tree` still represents
staged tree `52c40ca762396b3ef29b19466b9209dd3f6e6ca3`. Its independent
`pnpm --dir web run` checks passed for `check:wire`, `lint`, `typecheck`,
`test:strict-fixtures`, `test:auth-sandbox`, `test:functional-metadata` and
`test:unit`. The unit suite passed all 4,967 tests. The preflight used
the same absolute browser cache as the strict gate and
`TMPDIR=/home/tyler/c5web.CEPmxb`.

The combined coverage/component run hit its 240-second deadline. It
had recorded a failed configuration retention unit case after 11.143
seconds and exited before producing a passing coverage report. The
component log SHA-256 is
`889b8925023169b0860d0cce454029b7850fddada897919318725f457e77702d`.
The exact failing case passed when isolated using
`node node_modules/vitest/vitest.mjs run --project unit test/configuration-state.unit.test.ts -t 'replacement retention capacity refusal'`
from the detached `web` directory. Its log SHA-256 is
`ba09397ce4ebef004b0a5a3332ec9136c4ad3a4b37c18bc640701bd5ab00ff76`.
The default source component check remains pending in the strict gate.

The independent `build`, `test:browser` and `test:library-zoom` commands
then passed. Chromium passed 16 built startup and source-fixture checks.
The actual 200% Library zoom case also passed and recorded closure of its
browser process. The logs under `/home/tyler/c5web.CEPmxb` include:

| Log | SHA-256 |
| --- | --- |
| `test-unit.log` | `9809149afe5572dd94796eda8be0b06156bdcee00a13878f9df1532a33d449ec` |
| `build.log` | `36362c5b07ee96b0b7c6bfdfea81b62a14f12f144e677ca47952ad1a5007fa49` |
| `test-browser.log` | `23dcb8f170de7d4c1a26031cf2e995e1dedc49c906db59f04802c34f6439872f` |
| `test-library-zoom.log` | `3df83367a16a9489c0d816e34d38ae7d8e62edfcfd953ec767704560d54bd154` |

These are independent source checks. The full strict gate, installed NFS
acceptance and branch delivery remain pending.

## December 5 held test-4 launch chronology

The original case's retained effect journal and service events place the
possible mount dispatch at 3:27:51 p.m. EST on December 4, the mounted-root
hold at 3:28:38 p.m., and `ordinary-validation-launch-unverified` at
3:31:08 p.m. All three observations identify the same disposable case.
The latest retained audit log modification was 6:27:05 a.m. EST that day.
The available audit logs therefore cannot attribute the validation refusal
to a specific permission check. The exact launch predicate remains
undetermined.

The redacted reproduction of this read-only chronology is
`/home/tyler/c5diag.RybxIv/held-provider.log` (SHA-256
`351dbe542450f78a57e4953090af2822d50d889d71fa21a460603aacf3f8d2f1`).
It reconfirmed the prior immutable effect-journal digest. The original
provider still retains its exclusive archive lock and mount `1969`.

## December 5 indexed and direct-read browser checks

The indexed UI fixture passed on rerun with tracing in both `/` and
`/management` against candidate tree `52c40ca762396b3ef29b19466b9209dd3f6e6ca3`.
The first indexed run failed in the root browser profile and retained its
browser log. The direct HTTP/API React read fixture passed separately.

| Evidence under `/home/tyler/c5wb.VskudZ` | SHA-256 |
| --- | --- |
| `browser-indexed.log` | `1d95c23d98861457a41c760c03e3c2971e6cbb2c3b2b5034960dd00f69078501` |
| `browser-indexed-trace.log` | `ee8e2ba2765734fec2870c8dd241737160fda7487f89905ed4f8fd531c9478d4` |
| `tree/.scratch/cnc005-browser-indexed-trace/result.json` | `43a93a179a879e265fc17588986fb61b17a4cb51d76a2ed386c00eaebcfe5a61` |
| `browser-direct-read.log` | `882a5ad8c1d5e31b7a02525dc1020a966e2db259515ad85b8a6a7d209587cdcc` |

These source checks leave the strict gate and installed acceptance pending.

## December 5 resumed custody check

The case-local Unix API returned `running` for
`d79d3a0e3ba14842b85edb563114a31b`, with null observation and completion
and zero admitted jobs. The GET used the original issuer, PID `375306`,
and verified its Unix peer credentials. Host PID 1 and provider PID
`376303` independently reported mount IDs `1793` and `1969`. Provider
descriptors `39` and `43` retained the same exclusive flock. Descriptors
`47` and `49` retained the test-4 mounted root. The possible-effect journal
still had SHA-256
`9f4705871d52714b3eaad8dc01e69ec7a0edb2c8ef585cd50ccc0af22f994c6f`.

The existing wrong-UUID cleanup requires the original validator, its
stopped fence and its exact report and refusal receipt. This case has no
validation input or outcome. The Decision 181 recovery scope requires a
pre-Library fixture admission and original controller ownership. The live
test-4 mount belongs to an ordinary managed Library realization. Its
original owner must qualify a continuation or withdrawal for that scope
before the offline successor can reserve either fixture. The read-only
checks made no mount or provider changes. GitHub still reported main at
`d3b91e84f6bcc8ceb989a98ce7625cdca68c5dce` and no dedicated branch ref.

The detached candidate's default `pnpm --dir web run test:component`
rerun reached its built-in 240-second deadline and exited 143 before
writing an accepted report. Its retained log is
`/home/tyler/c5web.CEPmxb/test-component-rerun.log` (SHA-256
`73256fb74a95f22f6f56fd47de2ffbb03d5e3cd2d1293bf7e6a05a9f550147b3`).
An independent Vitest run with the same projects, coverage and reporters
ran for 259.14 seconds. It passed 5,365 tests and timed out at the
10-second per-test bound in the comparison capacity and replacement
retention cases. Both cases passed when rerun together without coverage
using `node node_modules/vitest/vitest.mjs run --project unit test/configuration-state.unit.test.ts -t 'comparison capacity refusal|replacement retention capacity refusal'`
from the detached `web` directory. The candidate leaves those fixtures
and their configuration controller unchanged. The isolated pass leaves
the required coverage and strict gate pending.

| Independent web evidence under `/home/tyler/c5web.CEPmxb` | SHA-256 |
| --- | --- |
| `test-component-direct.log` | `58edb301b8c8fd3ba3700a065a39da01ab7eead6d39e405530cf9fbfebfada01` |
| `direct-report.json` | `3d4fb2cd3a426e5153127d69325c4445564c6874bf6552ff5460490ee6a11e09` |
| `test-capacity-isolated.log` | `df4e6d4405dd2db31de9322b7eb3fcf912fb88076882d2e800ebbd3ce55adb33` |

The full database browser fixture reran with the same binaries and short
runtime parent, using `--workspace .scratch/cnc005-browser-database-rerun`.
Its root journey retained screenshots from all four 200% zoom routes
before the Python wrapper's 180-second subprocess deadline. The wrapper
recorded exit 1 without a passing browser report, with a forced browser
closure marker. The API and Caddy closure reports remained available.

| Database rerun evidence under `/home/tyler/c5wb.VskudZ` | SHA-256 |
| --- | --- |
| `browser-database-rerun.log` | `ff17a9e44c14b392e05521d66b292a7e14a9d1acc40aa8580824d71af0c79f5e` |
| `tree/.scratch/cnc005-browser-database-rerun/result.json` | `f563fa4342a7a8bc1a797faa493fdb07e87883fa5cde1f4921dd31ff9b085e76` |
| `tree/.scratch/cnc005-browser-database-rerun/root/evidence.json` | `a5e46f33af1865319505231bc37238d9461f3add087bbe59a1d1b416d24580c5` |

## December 5 strict source gate outcome

`scripts/check.sh --require-web --with-build` exited 1 after the Python
suite recorded 19,725 passes, one failure and 52 deselections in
11,801.20 seconds. Lock, generated wire, Ruff, Pyrefly and documentation
alignment passed before pytest. The default web and build stages of
this invocation were not reached. The staged tree at launch and at exit
was `52c40ca762396b3ef29b19466b9209dd3f6e6ca3`. The live worktree also
held these unstaged task notes. The strict log
`/home/tyler/c5g.QoUoYP/strict.log` has SHA-256
`ff2b40a81e55a829ca947931c9b9d295005f7bf287f85823c7e53ac7d06f546e`.

The only failing case was
`test_initialize_uses_frozen_binding_and_current_approved_pair[whole-export]`
in `tests/unit/test_storage_provider_api.py`. The local HTTP client timed
out on `GET /spec-identity` following successful target registration.
The isolated case passed in 7.23 seconds using:

```bash
uv run --locked --extra server --extra mcp pytest -q \
  --basetemp=/home/tyler/c5api.MYCtpA/p \
  'tests/unit/test_storage_provider_api.py::test_initialize_uses_frozen_binding_and_current_approved_pair[whole-export]'
```

The log `/home/tyler/c5api.MYCtpA/isolated.log` has SHA-256
`ad9dbf1392c4ecd30e32a3c2faa17096c7c53c834113aa8922c55cee6646c6a8`.
The complete provider API test module then passed all 11 tests in 63.82
seconds, including both export variants:

```bash
uv run --locked --extra server --extra mcp pytest -q --durations=8 \
  --basetemp=/home/tyler/c5api.MYCtpA/s tests/unit/test_storage_provider_api.py
```

The log `/home/tyler/c5api.MYCtpA/provider-api-suite.log` has SHA-256
`0a74c6978130fe5dab97d723b89376bba8259e3ab0914758195226f3b9293003`.
The timeout's cause remains undetermined. The reruns leave the strict
gate failed. After the reruns, the live case still reported zero jobs and
the original provider still held mount `1969` and the exclusive flock.
Installed acceptance requires the original test-4 owner's qualified
disposition and both-target workload evidence. The candidate and evidence
remain local on `cnc-005-publication-maintenance-2026-12-03`.

## December 5 exact-tree strict gate retry

The strict retry runs from `/home/tyler/c5wb.VskudZ/tree`. Its index
contains tree `52c40ca762396b3ef29b19466b9209dd3f6e6ca3`, and its tracked
working files matched the index at launch. The launcher repeats both
checks at exit. This copy excludes the newer execution notes and runs
without the independent component or browser preflights that used the
same host during the previous run.

```bash
TMPDIR=/var/tmp PYTEST_ADDOPTS=--basetemp=/home/tyler/c5retry.INOjcU/p \
  HFCACHE_WEB_INDEXED_RUNTIME_PARENT=/home/tyler/c5retry.INOjcU \
  HFCACHE_WEB_INDEXED_CADDY=/home/tyler/.cache/hfcache-validation/caddy-v2.11.9/caddy \
  HFCACHE_WEB_INDEXED_CERTUTIL=/home/tyler/.cache/hfcache-validation/nss-tools/usr/bin/certutil \
  PLAYWRIGHT_BROWSERS_PATH=/home/tyler/Projects/hfcache-cnc005/web/.cache/ms-playwright \
  scripts/check.sh --require-web --with-build
```

The live log is `/home/tyler/c5retry.INOjcU/strict.log`. Lock, generated
wire, Ruff, Pyrefly and documentation alignment passed before pytest.
The launcher writes the validated exit status to `exit` beside the log.
The installed check still shows the original provider and mount `1969`
in custody, with test-3 mount `1793` also resident.

The retained deployment's broker module matched the source of tree
`25a15efe1195789ef2e8b9ac00f915d600dd6f43` byte for byte (SHA-256
`0c42440b22a31960e78aa28ed05dad48b40594747cf4bf011586d8cfe1111832`).
That implementation keeps the original operation in `ORDINARY_EFFECT`
after launch refusal. Its observer enters validation launch only while
the mount helper fence is absent. The refusal occurs after assignment of
that fence, so polling the operation cannot run validation again. The
original broker's service checkpoint records `payload_execution=false`
at the refusal, and the payload directory has no test-4 validation
manifest. The candidate's explicit hold and journal diagnostic apply to
future launches. Reconciliation of this case still needs a supported
continuation qualified for its original managed owner.

## December 5 consumer metadata boundary rehearsal

The offline consumer probe followed an out-of-tree symlink at
`refs/current.json` when the external file contained the expected bytes.
The local rehearsal reproduced this on both fixture layouts. The probe now
opens independently checked references and manifests relative to directory
descriptors, verifies the qualified mount ID for each component, and reads
only ordinary metadata files. The existing consumer copy command and its
content verification remain part of the rehearsal.

The corrected probe copied and verified both local fixture publications.
For each layout it rejected a symlinked reference, a symlinked reference
directory, a mismatched mount ID and a FIFO before copying. The command was
`python3 -IB /home/tyler/c5consumer.kDf6CX/rehearse.py /home/tyler/cnc005-case2.2_wy9tfk/case-consumer.py candidate`.
It used disposable local copies of the earlier fixture data and made
no access to either NFS fixture.

| Evidence | SHA-256 |
| --- | --- |
| Updated draft `case-consumer.py` | `e0323331a9e13a564db5e49d524dd665341e73c4ed47cdbf3d5eaee83fe7448c` |
| `rehearse.py` | `0c7f2363e6fd0b82a7778f2ee0b0dbd065a914dcbd18f6895108124ad8e468ef` |
| `baseline-reproduced.log` | `d456dd6dd5e0ff6a862e9ac732aa210358d5232d41c5e6493143d0d02e1078eb` |
| `candidate.log` | `4187b6c65fec2f31c45e505892b87bc5c4ae21a9da4efc39851de5bbdf7c1b02` |

The updated probe remains outside the repository's staged candidate.
The strict gate retry and installed test-4 hold continue independently.

## December 5 successor reservation rehearsal

The older offline reservation template had an exact-ID exception for
test-4 mount `1969`. If test-3 had already been withdrawn, that exception
would have let the preflight pass while the original test-4 owner still
held the mount. The offline template now screens both designated fixture
exports without that exception.

`python3 -ISB /home/tyler/c5reserve.ZkKEar/check.py` exercised the actual
mount-table check with local process-view files. It used the current
test-3 and test-4 rows and a synthetic unrelated test-2 row. The old
template accepted a view containing only the held test-4 and unrelated
rows. The corrected check refused either designated fixture mount, alone
or together, and accepted a view containing only the unrelated test-2 row.
The rehearsal did not run reservation, allocate a principal, change a
service or mount, or open any NFS files.

| Evidence | SHA-256 |
| --- | --- |
| Preserved `reserve-before.py` | `f0ad7bbba1338902ddf09893c3f41b2d976885dae9a9a5ebe74bc776bd7880a5` |
| Updated `/home/tyler/cnc005-native-run3/reserve-native.py` | `5cd5f856d27f1e300bff6828d719e33d32c832586a85330c4af2f9599cac79a8` |
| `check.py` | `237f22cbee5d8ceaa61224d70c0a75bfdda16674e92aaa2bbbd915cf48eb17c9` |
| `check.log` | `67d7b5e03be7a78ae2449515f21e44a245ffbffdc91de8c16d69cb8c9abcbbae` |

The staged candidate is unchanged. The installed successor still
requires ordinary disposition of the original fixture mounts, while the
independent strict source gate continues.

## December 5 scoped fixture transfer fault

The offline Hub can now use `--abort-repository` for one named fixture
repository. The selected response advertises the full object length,
sends its first payload chunk and closes. Its final receipt identifies
the exact repository, origin and interrupted byte count, with
`complete=false` and `injected_fault=truncated-after-first-chunk`.
Other fixture repositories serve their complete payloads.

The local rehearsal used the CLI over HTTPS on loopback and trusted
only its generated fixture certificate. The client received an
incomplete response of exactly 65,536 bytes for `model-e-single`.
The original HEAD did not spend the fault and a second GET was refused.
The independent request for `model-f-private` completed and matched its
full expected byte length and SHA-256. The test verified the start and
final receipts against the original origin PID, port and fixture payload.

| Evidence | SHA-256 |
| --- | --- |
| Updated draft `hub-origin.py` | `f19579e062d0c056236fa6ba5efc6b05cd4737aea9c597af365685fe70987902` |
| `/home/tyler/c5fault.1tr6kR/check.py` | `e21d2e4d5fc892ccb491119f28412d97b48208b09df2d2fa94787f0d2cd19873` |
| `check.log` | `f404f176d1a961f39b67bc586851ab61eaf9d98d4a2b71ac06ca2ff0e5f3696a` |
| `observations/model-e-single.json` | `bd3cd77e78e4daac165bfa8f16137ff4e1cc7117851deae01a775650e8ffe01b` |
| `observations/model-f-private.json` | `dff777b98cb5394887bf35603b710583dd5e1b3b4e3f5d18a1d8d36104da583c` |

This rehearsal qualified the fixture transport fault on loopback.
Installed worker interruption, the filesystem/SQLite crash scenarios
and the resulting recovery still require the two ready test targets.
The draft remains outside the staged candidate.

## December 5 original-owner withdrawal dependency

The installed test-3 original owner in service `60d66507cca3` remains
parked on mount `1793`. Its captured runner calls `actor.reserve()`
before preparing withdrawal. The original bootstrap records lock device
`64768` and inode `148302788`. The live test-4 broker's descriptor `39`
matches that device and inode. Its descriptors `39` and `43` still report
the exclusive flock, and `47` and `49` still reference test-4 mount
`1969`. The test-3 withdrawal request is absent. Sending that request
while test-4 holds the lock cannot advance withdrawal.

The first installed step is a supported original-owner disposition of
test-4 operation `d79d3a0e3ba14842b85edb563114a31b`. After that owner
establishes a terminal result and releases the shared archive lock,
the original test-3 owner can qualify ordinary withdrawal. Independent
mount absence must precede the successor reservation. No withdrawal
request or mount, provider or NAS changes were made.

The exact-tree strict gate continued past 20% of pytest on
`52c40ca762396b3ef29b19466b9209dd3f6e6ca3`. The gate log and exit marker
locations are recorded above. This is a progress observation. No further
local harness rehearsal was started, and no branch was committed or pushed.

## December 5 supported disposition analysis

The live test-4 operation cannot be advanced by an ordinary API retry.
`POST /api/v3/storage-targets/{target_id}/operations` admits only a fresh
operation after target/version checks. The target still has the original
`realize` operation in `running`, so a second operation would not be
admitted while that work remains unresolved. The provider wire accepts only
`execute`, `observe` and `drain`; it has no stop, cancel or replay command.
The installed broker's `request_stop` method is internal and is not reachable
from the selected API lane. A provider restart would lose the in-memory
ordinary mount preparation, fence and manager reservation. Its journal
already contains the possible-effect event, so the normal `realize` path
refuses to reconstruct that mount. A new managed `validate` operation also
requires the exact retained manager reservation from the completed
realization, which only the held broker has.

The separate test-3 owner is parked and cannot reserve the shared archive
lock while test-4 holds it. A plain unmount, forced detach, SQL edit,
journal removal or fresh target registration would discard the uncertain
owner evidence and is not a supported disposition. The first safe resume
step remains: the original test-4 owner establishes a supported terminal
continuation or ordinary withdrawal, releases its archive lock, and the
test-3 owner then completes ordinary withdrawal. Only after independent
absence of both designated mounts may a fresh successor reservation run.

## December 5 strict gate environment failure and retry

The first exact-tree strict run reached the final web read-fixture stage
after the Python suite and the earlier web checks completed. It exited 1
because the detached gate tree had no `web/.cache/ms-playwright`; the
read-fixture script intentionally resolves the pinned browser under its
own repository root. The retained browser log records
`Required pinned Chromium is missing; provision it separately. No test was
skipped.` This is a gate-environment gap, not a product test failure. The
failed gate log `/home/tyler/c5retry.INOjcU/strict.log` has SHA-256
`622fdcbe50cd1752d95f266cb8162d9bc12282c6efced7afe8be80b1e0021210`;
its exit marker is `1`.

The gate tree now has an untracked `web/.cache/ms-playwright` link to the
worktree's pinned browser cache. The focused read-fixture rerun passed:

```bash
cd /home/tyler/c5wb.VskudZ/tree
TMPDIR=/var/tmp uv run --locked --extra server --extra mcp \
  python scripts/check-web-read-fixture.py
```

The rerun log is `/home/tyler/c5retry.INOjcU/read-fixture-rerun.log`
(SHA-256
`c5552e7e141f36a221dd89fb7804711a6e36e57e5df061e285332ea0c99bf181`).
It retains a new owned read fixture and reports
`Real HTTP/API React read fixture passed; Caddy/Basic/installed acceptance
remains separate.` The complete gate is running again from the same
tree in `/home/tyler/c5gate2.T32Wf8` with the pytest base reused.

The second complete gate passed the Python suite and the earlier web
checks, then exited 1 in the component stage. One case,
`comparison capacity refusal preserves only the last admitted comparison
and original draft` in `web/test/configuration-state.unit.test.ts`, hit
its 10-second test timeout after a 209.57-second component run. The
component report retained 5,366 passing tests and one failure. The
failure is a load-sensitive fixture timeout, not a publication or
maintenance assertion. The exact case passed in isolation on the same
tree in 2.38 seconds:

```bash
cd /home/tyler/c5wb.VskudZ/tree/web
TMPDIR=/var/tmp node node_modules/vitest/vitest.mjs run \
  --project unit test/configuration-state.unit.test.ts \
  -t 'comparison capacity refusal preserves only the last admitted comparison and original draft'
```

The second gate log
`/home/tyler/c5gate2.T32Wf8/strict.log` has SHA-256
`4b886f79ec30997867c0cbe3bdb9f00ae64924c8e9f827cf639c03ea0209433b`.
The isolated log
`/home/tyler/c5gate2.T32Wf8/isolated-configuration.log` has SHA-256
`9cb69abc4b5f904c2431eeaf8c1996acbf87240ec8a5f4e3a164a5f36c8eb515`.
The full gate is being rerun; no source or test change is made for this
timing failure.

The third complete gate again passed pytest and the earlier web checks,
then exited 1 in the component stage. A different load-sensitive case,
`replacement retention capacity refusal preserves the admitted original
draft and buffer`, timed out after a 204.12-second component run. The
third gate log `/home/tyler/c5gate3.PuTtvh/strict.log` has SHA-256
`c75e8c939e181a59e86227c5f81a85bee369cdee2525d9df24a515c1fb632352`.
The component suite is CPU-sensitive on this four-CPU writer while
unrelated provider processes remain resident.

The exact component command was rerun with two Vitest workers:

```bash
cd /home/tyler/c5wb.VskudZ/tree
VITEST_MAX_WORKERS=2 TMPDIR=/var/tmp pnpm --dir web run test:component
```

It passed all 5,367 tests with no skipped tests and met the coverage
thresholds. The log
`/home/tyler/c5gate3.PuTtvh/component-2workers.log` has SHA-256
`689463ec38afcf4fa2e880bf2f674858bfd27a10b099a05be449812b6ac1bd03`.
The final complete gate is running with `VITEST_MAX_WORKERS=2`; no source
or test file is changed for this environment bound.

The fourth complete gate, run with `VITEST_MAX_WORKERS=2`, passed the
component stage but exited 1 in the Python suite. It recorded 19,725
passing tests, one failure and 52 deselections in 10,748.72 seconds.
The failure was
`test_real_each_original_self_and_passive_fdinfo_but_no_other_original[trusted-role-slot-0.service-writer-leaves0]`
in `tests/unit/test_effect_role_cohort.py`: its real probe returned 1
after the join. The gate log
`/home/tyler/c5gate4.sqkjRV/strict.log` has SHA-256
`e01a4e6c0c7bf118429892502766f3657e8105ca86bab83773a6a658a1a511a3`.
The exact node passed in isolation on the same tree in 1.60 seconds:

```bash
cd /home/tyler/c5wb.VskudZ/tree
TMPDIR=/var/tmp uv run --locked --extra server --extra mcp pytest -q -s \
  --basetemp=/home/tyler/c5cohort.Mq7pZ/p \
  'tests/unit/test_effect_role_cohort.py::test_real_each_original_self_and_passive_fdinfo_but_no_other_original[trusted-role-slot-0.service-writer-leaves0]'
```

The isolated log `/home/tyler/c5cohort.Mq7pZ/isolated.log` has SHA-256
`3f8b6cf4cecabbc82afb4f7c6ae916ee94ce5dfd44b7610c41b24864b55e2868`.
The host remained under unrelated provider load; the source gate has not
produced a clean full run. No source or test change is made for this
timing failure. The installed test-4 custody and shared lock remain
unchanged.

## December 7 amendment and installed disposition proposal

The dedicated branch and its separate working tree started clean at
`bfca4ca03fb786763cb2516a4c08bb4d86a2d1e7`. The original checkout was on
`main` at `d3b91e84f6bcc8ceb989a98ce7625cdca68c5dce`. No prior review
constitutes new qualification. CNC-005 remains active.

The [installed follow-up](#december-7-installed-follow-up) amends current
custody and records the additional commissioning prerequisite discovered on
the provisioned writer.

An authenticated GET to the case socket (peer PID `375306`, UID/GID `62678`)
returned `running`, no completion and no observation for realization
`d79d3a0e3ba14842b85edb563114a31b`, target `fb0ec2294dd341a5988790e1f219bfc2`.
A consistent online SQLite backup independently contained that row and zero
jobs and passed `integrity_check`. The Root-only baseline bundle is
`/var/tmp/hfcache-2e8827fdfd3e-custody-cakmm0rg`. Its inventory SHA-256 is
`d526b5d25679701ce66da150131ee1846ec22912ac21b736ddc5bcec9fac1fa5`; the
SQLite image is `210d2c124fcf11a22efcda2852e7843928251e462a421f52b4838f8bdc7c69b2`.
It includes the legacy operations directory, provider and original-holder
journals, origin inode metadata, pid/start/cgroup and mount views. The first
possible-effect file still hashes to `9f4705871d52714b3eaad8dc01e69ec7a0edb2c8ef585cd50ccc0af22f994c6f`.
Absence of validator output in the old case leaves launch uncertain.

**Proposed authority for this case only.** Follow
[disposable provider retirement](../../../recovery.md#retire-a-disposable-provider-installation)
with these concrete bindings. Recheck all values immediately before acting.

1. Keep the UID allocator `hfcache-stg006-principal-2e8827fdfd3e.service` and
   the parked test-3 service `hfcache-storage-provider-test-60d66507cca3.service`
   (PID `374926`) alive. The case API and broker are `hfcache-api-test-2e8827fdfd3e.service`
   and `hfcache-storage-provider-test-2e8827fdfd3e.service` (PID `376303`).
   Compare unit fragments and running invocations with the retained enrollment.
   Inventory the case's static effect witness, job-recovery template and cold
   qualification, writer/verifier qualification, supervisors and slots 0/1.
   Check triggers, pending manager jobs, containers, mounts and lease holders.
   All input and output data, selected/legacy stores, two original locks,
   both journals, unit files and the UID remain in original custody.
2. Under exclusive host-operator control, persistently mask **only those
   enumerated case admission and executor units**, leaving the allocator and
   parked owner available. The December 7 unit-file inventory gives the exact
   mask set below. Expand `CASE` to `2e8827fdfd3e` and each brace to the listed
   literal alternatives. Compare the expanded list against the current manager
   and reviewed fragments before applying it.

   ```text
   hfcache-api-test-CASE.service
   hfcache-storage-provider-test-CASE.service
   hfcache-effect-witness-CASE.service
   hfcache-job-recovery-qualification-v3-CASE.service
   hfcache-job-recovery-test-CASE@.service
   hfcache-job-{writer,verifier}-qualification-CASE.service
   hfcache-job-{writer,verifier}-test-CASE.service
   hfcache-job-{writer,verifier}-test-CASE-slot-{0,1}.service
   ```

   The original fragments live under `/run/systemd/system`; verify higher
   priority masks and loaded state, and that reloading the manager will not
   apply unrelated changes. Exclude manual case launches. Freeze the two
   named API and broker cgroups, confirm `frozen 1`, no new jobs or helpers,
   and `populated 0` in `hfcacheq2e8827fdfd3e.slice`. Capture a second consistent
   SQLite backup, check integrity and foreign keys, snapshot the legacy store,
   native journals and all cgroup/FD/mount identities. Preserve the selection
   and protected configurations separately without exposing tokens.
3. With separate explicit permission, terminate the frozen issuer and broker
   using `systemctl kill --kill-whom=all --signal=KILL` on **each exact named
   unit**. Both set `SendSIGKILL=no` and the broker has an infinite stop timeout.
   This administrative termination permanently abandons their volatile reservation.
   Prove every pinned task's exit and both cgroups' removal, the job slice
   still empty, no transient mount helper, listener or restart, and no possible
   case actor outside the fenced groups. Preserve any in-flight or uninterruptible
   work as unresolved. Do not proceed on PID disappearance alone.
4. Open `/opt/hfi-2e8827fdfd3e/runtime/hfcache.lock` noncreating, no-follow
   and nonblocking. Retain an exclusive flock on the original `64768:148302788`
   and recheck the named inode. Verify test-4's NFS child from creator
   `83ded8863d06`, ID `1969`, parent and underlay, namespace and full export
   identity against the captured rows. Exclude surviving descriptors, aliases,
   overmounts and descendants. Under that exclusion perform one ordinary
   `umount -- /run/hfcache-qual-2e8827fdfd3e-mounts/fb0ec2294dd341a5988790e1f219bfc2`.
   Require zero return and independent host/namespace absence after the call.
   Keep a custodian and the fence on any refusal or ambiguity. Preserve the
   abandoned SQL `running` record and record the administrative physical result
   and unknown validation outcome in a new fsynced Root-owned receipt.
5. Only after test-4 absence release the administrative flock. The parked
   original command requires both case cgroups gone, the worker slice still
   present and empty, and only its original mount in the two-target inventory.
   Requalify the captured runner (`4981d92fd78b9a77129fd8978bb4735fbae51c33a0e0db108c0718e41fcf1a6d`)
   and `original-parked.json` hash (`6bedfa2129e476ad43e8d8f19a13769f1d7b2d26d7d5b3b37a4e9169522b2442`).
   Publish once, without replacing any existing file, a Root-owned `0400`
   `withdraw-original.json` under `/opt/hfi-2e8827fdfd3e/evidence` containing
   `{"case":"2e8827fdfd3e","parked":"6bedfa2129e476ad43e8d8f19a13769f1d7b2d26d7d5b3b37a4e9169522b2442"}`.
   Stage complete bytes on the same filesystem, fsync, publish exclusively,
   remove only the owned staging name and fsync the parent. Observe that
   original owner's `original-retired.json`, helper/holder retirement, test-3
   mount `1793` absent and original fixture lock free. Independently compare
   host and witness tables for both exact paths, sources **and their aliases**
   before fresh reservation. Preserve both children and both lock files. Keep
   the retired case inhibited. Production, test-2, NAS policy and the
   unrelated allocator are outside the proposed actions.

Steps 2–5 require specific operator approval. The evidence capture and unit
inventory above performed no fencing, termination, withdrawal or successor
reservation. Installing a new broker over this instance cannot supply the
missing original-owner prelaunch proof.

### Historical strict gate correction

The raw exit markers, ordered stage headers, pytest summaries and SHA-256 of
these five logs were re-read. The December 6 selector/progress summary
conflated separate invocations. All five exited 1.

| Retained run under `/home/tyler` | Python passes / failures | Last stage | Observed failure |
| --- | ---: | --- | --- |
| `c5g.QoUoYP` | 19,725 / 1 | pytest | Provider API `/spec-identity` HTTP read timeout |
| `c5retry.INOjcU` | 19,726 / 0 | real API React read fixture | Missing checkout-relative pinned Chromium |
| `c5gate2.T32Wf8` | 19,726 / 0 | web component | Comparison-capacity case timeout |
| `c5gate3.PuTtvh` | 19,726 / 0 | web component | Replacement-retention case timeout |
| `c5gate4.sqkjRV` | 19,725 / 1 | pytest | Real slot cohort process returned 1 |

All five deselected 52 opt-in Python tests. The fourth retry never reached
its web component stage. The two-worker component pass is a separate invocation.
The recorded gate-4 log lacks the child traceback. A deterministic new
reproduction at the old `join.json` publication boundary cannot identify
the historical exception. The HTTP timeout's cause also remains undetermined.

### Recovery candidate, validation and delivery

The original actor now offers a prelaunch abort only under the captured v2
cleanup approval. The registered controller observes that offer and sends
`drain` for its original committed intake. The actor revalidates the journal,
actual registered locks, original mount and helper fence, then records the
prelaunch disposition, withdrawal and physical absence. SQL records a failed
realization with unavailable health and no validator identity. The broker
retains the lease until SQL readback, durable ACK and native retirement.
An ambiguous launch or failed withdrawal stays held. Decisions 176, 180 and
186, INV-026 and the provider, schema, recovery and deployment contracts
describe these boundaries. Publication and maintenance implementation remains
the baseline candidate.

Both parent handoffs in the effect-role fixture now use its existing complete
file publisher, including cleanup. A real child on the `bfca4ca` parent with
diagnostic capture reported `JSONDecodeError` at `join.json` under a controlled
open-before-write interleaving. The regression exercises normal and interrupted
publication with a partial staging write. The original child runs the fixed
launcher and keeps a per-process diagnostic in the owned fixture directory.

The [installed workload](../../../../tests/fixtures/cnc005/README.md) has
versioned renderable probes for the origin, provider/Jobs API, transfer/Verify
overlap, commit ranges, actual maintenance contenders, consumer copies and
mount postchecks. The nonsecret commissioning input bundle has 34 members and
SHA-256 `7ad3d8e11d5692d006b346560adc2fa1676029658a9b05990b8cf2ebc961990d`.
The verified content-addressed copy is under
`/home/tyler/.local/share/hfcache-qualification/bundles/`. The compiler and
installer templates include their source identities. The case requires its
own protected enrollment, creator receipts, live reservation and credentials.
The cache contender previews the exact cache SHA through purge and invokes
the product's apply entry under contention. The December 5 local wrapper
around the cache primitive remains historical evidence of its separate lock probe.

External execution evidence is in `/home/tyler/c5r.pNlhsz`. Per-invocation
JSON records identify the command, source, start and end tree, host, material
settings, exit and log digest. `legacy-race` and `cohort` have separate
exit/log files. `legacy-diagnostics` preserves the actual restricted-child
traceback. `recovery1` recorded 82 passes and a stale v1 golden expectation.
Its correction preserves the original v1 golden and adds separate v2 examples.
`prelaunch1` exposed a missing local underlay directory in the success fixture.
`wire-withdraw` and `wire-withdraw2` exposed incomplete and mismatched simulated
ancestry. The corrected wire fixture retains the actual local ancestry through
the root. `wire-withdraw3` then reached the expected failed withdrawal cohort
with a more specific hold. `source-focused` recorded 237 passes and two
initialize-driver fixture failures; the fixture constructed a session without
its new initialized offer slot. All earlier invocations remain available.
`close-and-controller` passed its three prelaunch cases including a real flock
release, and the protected legacy case artifact `c414b9a9…` accepted the v1
report and refused v2 on local readback. Consult `delivery.json` in the
external evidence directory for the final staged tree, candidate wheel,
capsule, completed check results and separate acceptance gates.

The writer preflight exercised Python 3.12 and 3.14, Node 24.18.1, pnpm
11.18.0, both pinned Chromium executables in the expected checkout cache
and short Unix sockets. Four CPUs remain shared with the live services.
The prior retry's pytest directory alone occupied 6,800,838,656 bytes and
278,258 inodes. The branch filesystem had only 2.4 GiB free. The full strict
gate was not launched here. Supply an idle authorized Linux builder and
scratch for that workload plus build and browser output. The exact-candidate
strict gate and all installed workloads remain outstanding; leave this
candidate uncommitted until the repository gate passes. No new enrollment,
service change, mount action, production rollout or push is part of this handoff.

## December 7 installed follow-up

The operator authorized publication of the working branch and the specific
administrative disposition of `2e8827fdfd3e`. The delivered commit was
`d606406e178c2fa7607f599c501f63d445459320`, tree
`9a5883182fab2637718a4f8860b35339bfc61960`. Its focused source run passed
262 tests. The wheel SHA-256 was
`4c565b7053da4c3942fa48118ffd12e30fe2c90cf2c0ca42365396b502176ae4`.
The base and named issuer capsule manifest digests were
`aae1a987b40cf7ba8262c38203711a0e85dbebc76e20a1a9bf8b117acc329800` and
`0d2bc5ac087ab5efd145ecef33f9a22148cd600fbc281897c8094db36863dbba`.

The old-case authority was exercised after revalidation. The operator
record is `/var/tmp/hfcache-2e8827fdfd3e-retire-_cdkkg5_/disposition.json`,
SHA-256 `675229d88b933d8854825c9cdb36cf5bb99ed4e47811338596fb101ef75acac1`.
The frozen and post-retirement SQLite backups match. The original historical
operation still reads `running`. The administrative record establishes actual
issuer and broker retirement, ordinary withdrawal of mount `1969`, the parked
owner's withdrawal of `1793`, and independent absence of both exports before
fresh reservation. The old unit masks, allocator, journals, lock files and
creator-qualified children stay in custody. Test-2 retains its separate owner.

On the provisioned host the new installed case `cdcf89c2a477` qualified the
original test-3 mount `923` with validation `170c5fa470f84844881d95ac4a11913f`.
Managed test-4 realization `90cb75c78f5a4aa5b358792ae65831d8` reached its
validator and succeeded on mount `1002`. Both operations received durable
native stopped acknowledgments. The host credential probe refused job
commissioning. The service UID `62370` could traverse both host targets,
and the two rendered seats each selected a supervisor configured for one
slot. Zero jobs were admitted. The installed overlap, publication, Verify,
maintenance-executor conflicts, interruptions and independent copies remain
outstanding.

The original authenticated controller drained and disabled the managed
target. Operation `6a4c365dc5b84ad3864645bb04bd1e6e` completed its ordinary
withdrawal. The native stopped acknowledgment SHA-256 is
`dd44084a79896ca8cd806ddc086b4614ce5cb385c5c5e8dc2a60ae13b489cad1`.
The independent host and original broker postcheck found test-4 absent.
Issuer `1617576` exited through its normal manager stop. Broker `1617630`
then entered its permanent hold on the final manager `GetUnit` lookup for
the exited issuer. It retains registered startup and SQL lock descriptors.
The fixture origin exited normally. The Root-only inventory
`/var/tmp/hfcache-cdcf89c2a477-held-close-rwnsbyy0/inventory.json`, SHA-256
`da58c57372cd87c7d5ba3c4abed83111b10795c511b52ab62da7a038ba9f4fe1`,
records 41 namespace views, all three successful provider operations, both
journals and a consistent SQLite backup. Detailed invocation receipts live
under `/home/tyler/c5i.78b514vx/`.

**Specific authority still required for this case.** Revalidate that inventory,
the same boot and broker invocation `dc99cd24a370406eb0a3ad51f9967b01`.
Mask exactly the 13 entry fragments listed in `fence_fragments`, preserving
the allocator and the parked holder. Verify the manager's fences and the empty
worker slice. Freeze only the pinned broker cgroup, preserve a second backup,
journals, descriptors and mount evidence, and send `SIGKILL` only to that
broker cgroup. Prove original pidfd retirement, cgroup deletion, continued
test-4 absence and the parked holder's uninterrupted custody. Publish its
exclusive Root `0400` `withdraw-original.json` for case `cdcf89c2a477` and
parked digest `6296f9513bbb811ffd3fa3910c474478cc4ba8a5693aa8a4cefdce9137eacb40`.
Require its retirement receipt, both original lock identities, and independent
absence across live mount namespaces before another reservation. The earlier
administrative approval applied to `2e8827fdfd3e`.

For the next fresh case, qualify the [commissioning assets](../../../../tests/fixtures/cnc005/README.md)
with a one-use host search grant, a shared two-seat count and an issuer unit
reference held by the authenticated manager connection. Deliver both full
bound specifications to native enrollment using one read transaction and
compare their versions and digests with the authenticated API. First prove physical
validator retirement, both exact SQL results, zero jobs, the original archive
lock and no legacy search handles. Withdraw only the named grant on the
Root-owned local parent. Then prove denial under actual host credentials and
traversal through the independent confined role views. Keep both denials
and original physical identities in force throughout admission and drain.

The 34-member successor commissioning bundle has SHA-256
`b4165eb0566130c4b77ef9dafae24af63cb29cd36b51b6f8f65720d2cdd2707c`.
Its parent `b994e05783cfa6e1cbadfb62a2e2eab0191004a84da8da264c20902050983e5a`
preserves sealed file modes on copy and protects the storage policy parent
after SQL seed. Both earlier bundles remain available. A real systemd user
manager retained the original unit through pidfd retirement and MainPID `0`,
then collected it after release. The renderer produced all six live writer
and verifier fragments with matching counts. On two private local tmpfs
mounts a real unprivileged process received `EACCES` on both host paths
after the ACL withdrawal and retained traversal in both role projections.
The named NFS case must establish these properties on its own live resources.

The build environment is now an isolated local KVM guest with both required
browser binaries at the checkout-relative pins, the locked runtimes, short
sockets and over 27 GiB available at preflight. The first strict invocation
for `d606406` uses the two-worker Vitest limit. Its immutable source and
per-invocation records are under `/home/tyler/c5v.nedr163j/`. Each successor
tree requires its own gate result and artifact comparison.

### Source pressure and installed mount identity checks

The first guest invocation on `d606406` exited 1 in pytest with 19,734 passes,
five failures and 52 deselections. The complete log in `strict-1` under
`/home/tyler/c5v.nedr163j/` has SHA-256
`98446965560699acd1b43d02b540b7209905d8ccbe59dd848fcd1fc85046e61f`.
The 20-reader headroom fixture recorded three real progress commits and seven
CAS commits. A separate controlled run delayed cold SQLite connection setup
by 65 ms per reader and reproduced a lease deadline at snapshot release.
Qualifying one new connection per round before taking the 20 measured snapshots
passed that interleaving with the original deadline, control headroom and write
assertions. The guest traceback confirmed the same expiration at release.

Three Sync event-trail cases also assumed the interactive log format. The
original cases passed in a shell and failed in a real transient systemd unit.
The writer emitted 18, 18 and 11 events in both invocations. The unit added
the documented syslog priority prefixes, which the fixture discarded. Each
case now checks both formats, the corresponding severity and the original
sequence, run ID or failure fields. All six cases passed from each launcher.
`sync-event-diagnostic` alongside `strict-1` retains both pairs of runs.

The fifth failure occurred in the wire-model corpus during the indexed health
read after recording unavailable storage. The real snapshot deadline expired
when installing visibility callbacks. The elapsed time before each callback
was unavailable in that invocation. On the same guest the original test passed
both in isolation and after collecting the full suite. Both runs performed
44 real installations and had at least 975 ms of the 1,000 ms query budget
left after the first visible query. The corpus test now runs the standalone
fixture's generator in a fresh interpreter and reads its complete JSON. It
retains all original and incorrect model assertions. The cause of the earlier
delay remains unconfirmed.

A read-only replay of the earlier commissioning probe accepted a substituted
host mount ID with test-3's original native acknowledgment.
The amended probe compares both validators' recorded host mount and filesystem
identities with kernel mountinfo and the NFS client volume table. In the
installed capsule it matched mount `923`, refused a changed mount ID and FSID,
and refused the withdrawn test-4 identity on test-3. This read-only check used
retained API and SQL evidence. The fresh cohort requires its own live results.

The case-specific disposition driver, observer, capture program and instructions
for `cdcf89c2a477` are in the retained bundle
`947f8e82e75d5cd425f05ecb2166cc70b138bb7c1c4dd898585b304c7d2043bb.tar.gz`
under `/home/tyler/.local/share/hfcache-qualification/bundles/`. Its read-only
preflight verified all 13 fragments, broker and holder births, both recorded
NFS identities and the original lock inodes. The administrative phases still
require the operator grant described above.

### December 7 task-level search-handle qualification

The host-search closure fixture read credentials and file descriptors through
process leaders. Linux exposes these through each task in `/proc/PID/task/TID`.
Before admitting jobs, inspect every task whose credentials include a legacy
UID, including the reserved service UID. Check its descriptors, root, working
directory and mappings both before and after the ACL change. Preserve the same
archive lock, stopped validation receipts, physical identities and empty job
cohort throughout closure. This refines the evidence for the existing legacy
exclusion in decision 184 and INV-025.

A read-only survey of `cdcf89c2a477` on December 7 inspected 739 tasks, including
388 nonleaders, and 13,145 descriptor observations. Only holder `1613338`
had a descriptor on test-3 mount `923`. Its covered directory descriptor
also matched the parked receipt. Both bracketing native mount surveys passed.
The inspection performed no administrative actions. The fresh cohort still
requires its own host and confined-role evidence.

The regression observes both live tasks of an unprivileged child. It checks
a clean survey, refusal when a live worker's mappings cannot be observed,
and refusal while the child holds a real mount descriptor. Preserve the
per-invocation results in the `task-handle-qualification` directory beside
the guest evidence. Source qualification of this amendment requires a
strict run on its own tree and matching wheel.

### December 8 full-size Library import and installed cache evidence

The `strict-04c8660-w3` invocation recorded a failure in
`test_full_interchange_count_fits_default_budget_and_excess_is_classified[10001]`.
Both preserved SQLite files passed integrity and foreign-key checks. The
10,001-row-budget case had zero Library owners, entries or audit rows. The
10,010-row-budget case committed its import and the additional test edit.
The live log, exact collection order, and copies of both databases are
retained under `/home/tyler/c5v.nedr163j/library-diagnostic/`. The failure
marker and database contents identify the case and its committed state.
The original traceback is needed to establish the failing call.

On the unchanged candidate, both cases passed in an instrumented fresh
process. The first 10,000-entry import took 989 ms from the beginning
of its privacy guard to the caller's return. All repositories in this
fixture had empty tags and dependencies. The two SQLite statements for
those empty collections together consumed about 163 ms. Limit the import
change to avoiding scans that can insert no child rows. Preserve the
original input, atomic transaction, registry guard, budgets and refusals.
Exercise mixed and empty collections, ordering, late rollback and the
full-size interchange before qualifying any successor tree and package.
INV-024, INV-025 and decision 168 retain their existing contracts.

The changed import binds SQL NULL to `json_each` for each wholly empty
child collection. The full payload is still validated and supplied to the
other guarded inserts. On the old code three of the four new mixed-input
cases caught a redundant scan. The fourth, with both collections populated,
passed. On the changed code all four cases passed, including the ordered
repository round trip. Both full-size settings passed. The measured import
intervals were 668 ms and 605 ms, with each empty child statement below
1 ms. The Library state, Library privacy and authority import suites
passed 103 tests. These probes exercised the original public entry points
on local SQLite. Source delivery requires the independent strict gate.

The installed cache check also requires a physical sample. A real purge
preview on an owned local publication listed its SHA with an empty SDK
cache. It listed the same SHA after the fixture snapshot and blob were
present. The retained case `94d3d4b235b0` harness bundle
`9b55f682027e16fcce5b4f095337a374c3ebe1e54304efe892781a2b4c2138c8`
adds the read-only SDK member check to the measured maintenance refusal.
It binds both samples to the fixture transfer, locator, original NFS
identity, snapshot entry, and backing-file inode and digest. Its local
checks include loss of the member and replacement by a byte-identical inode.
An installed successor needs its own case, source and artifact binding and
physical results. The administrative grant for `cdcf89c2a477` remains open.

## December 8 installed witness refusal

The operator subsequently authorized the documented retirement of `cdcf89c2a477`.
The original broker pidfd reported exit, its cgroup disappeared and the original
holder ordinarily withdrew test-3. The frozen and post-retirement SQLite backups
match. The disposition SHA-256 is
`95e928af9b1a46c5dd79705183d5e7c767d6acef126afb4aef01138e89306afa`.
The fresh survey qualified both designated filesystems absent across 41 mount
namespaces. Two references to old mount number 1002 were independently identified
as the local XFS root. The executed procedure amendment and receipts are retained
in the content-addressed bundle `dd7d67325695244dbfbc7ac3bc9318513394141d72e671826e495865d4330265`.

Fresh reservation `3a920ba8b200` matched tree `7159dbcb6044c2b7d2945c0e350d20aebbad3826`,
wheel `51a5b18f47df141f21babd1d3af7eca78ab9da57caba79cba5c8b1677a6f839f`
and named capsule `6bcb5b95b608d689cfdf3e0a0a373435b9cb4c3ab1ffc9fff8605b81ca398f0e`.
All 433 installed package members matched the wheel. Original validation
`1acd8db37f364bcb9c8f53f535788eec` and managed realization
`075431024e0b4030a33950bdc53801fd` succeeded. The managed observer expired
first. Its original operation reached a stopped acknowledgment and closed its
archive lease. Five service and login identities each received `EACCES` on
both host paths. Both numbered writer and verifier seats were enrolled and
their private VFS views could traverse both exports under the selected UID.

Two same-target Syncs were admitted. The original worker completed its
handshakes and received EOF for `plan_effect`. The original Root witness
received `EACCES` on `stat("/proc/1/ns/mnt")` after its Landlock restrictions
took effect. The request never reached an attempt or capacity allocation.
Both jobs were cancelled through their original API while still queued.
All four original seat processes and both supervisors retired. The original
issuer confirmed its return to global mode with dispatch draining. The
broker ordinarily withdrew test-4 in operation `39fd55895ee2403b948f00719a2a9670`.
Both the original issuer and broker retired, then the parked owner ordinarily
withdrew test-3. A fresh survey found both filesystems absent across 42 mount
and 25 network namespaces. The protected disposition SHA-256 is
`9de4d535696c6f9858c8ccf6283c00d1ce8b2c8098775b3fb8939863a308f3f9`.
It identifies the consistent control backup and 76 retained evidence files.
Installed overlap, publication, Verify, maintenance contention,
interruption and consumer-copy acceptance remain outstanding.

Qualify a read-only kernel mount-table handle opened across matching original
PID and mount namespace observations before witness confinement. Each subsequent
challenge must compare the live pinned view with fresh PID 1 reads, recheck
the original identity and refuse disagreement or loss of the handle. Test a
live mount change and a changed namespace under real confinement. Preserve the
existing admission, broker, lock, activation and executor checks. The final
candidate requires its own strict gate and installed cohort.

The source regression exercised a live mount change, a different observer
table and a subsequent PID 1 namespace change under the production Landlock
restriction. The focused witness and harness checks passed 19 tests. The
workload reader now compares the original Sync selector request with the
semantic intent and binds every submitted admission guard to its frozen
entry or storage field. It matched both installed cancellations and refused
substitutions for each of the eight submitted fields.

## December 8 installed planning and fixture endpoint

Case `6cda6855e97e` used tree `c846fb0c2d7efec3be4dc8f7b112bd2d74b4a293`,
wheel `1528f074a51fcbf7b6c37a12b7f52399aa6912fcc211023cf28f6f2477d3b09f`
and named capsule `f99472469a85da6cad59787f93621a335bbce3cdde453cce9fb5995c8ef3be32`.
Both native operations succeeded. The mounted validator outlived its first
observer. The GET-only observer followed the original admission and the broker
confirmed its stopped acknowledgement and lease closure. Seven identities
received `EACCES` on both host paths. All four numbered seats enrolled and
traversed both targets in their private views.

The original issuer visited both admitted same-target Syncs. Both writer
seats exited. The control-store backup and the original API receipts show
zero attempts and zero capacity allocations. The origin recorded zero
payload transfers. The original API cancelled the two queued jobs and
confirmed dispatch drain. The pre-cancellation backup SHA-256 is
`482746674e24f75fe15eb2aff88365c5be5bdcf68396bb496d0da9331b1d94fb`.

The workload launch used port 44529 from the browser-origin setting. The
protected writer configuration selects `https://127.0.0.1:44531` for Hub
requests. A separate process using the installed writer restrictions and
service UID proved the physical test-3 identity and received `ECONNREFUSED`
from the configured Hub. With the fixture listening on port 44531, the
same checks read the expected commit, tree and cold-cache state. Those
observations establish the configuration error. The original workers' final
protocol exchanges were not recorded. The two cancelled jobs provide no
installed transfer evidence.

Bind the workload origin to a case-specific receipt derived from the
installed writer configuration. Refuse a new Sync until TLS metadata for
its repository is served on that endpoint using the case certificate.
Exercise distinct REST and Hub ports and refusal of an unreachable or
incorrect origin. Recommission fresh original seats after ordinary
withdrawal and independent absence. Run the installed scenarios and the
strict gate against matching source and artifacts. CNC-005 remains active.

The two writer seats retired before claiming work. Their original coordinators
refused replenishment. The other seats and supervisors subsequently retired
under confirmed dispatch drain. The original controller returned to global
mode. Managed withdrawal `de457ba0418c4534834698623e41ab30` reached its
stopped acknowledgement and closed its archive lease. The issuer and broker
exited ordinarily, then the original parked owner withdrew test-3. The
independent survey found both filesystems absent across 43 mount namespaces
and 26 network namespaces. The disposition records the final control backup
and 76 evidence files. Its SHA-256 is
`3d94d2166c19c6e0d4d87c3e43cf88e9e1d3cb24f750faf61a76c9f32ed68b55`.

The amended workload harness checks the case, installed certificate, writer
endpoint and selected repository before a new Sync. The focused witness,
host-search and workload fixture run passed 20 tests, including separate
browser/Hub sockets, a refused connection, a valid TLS read and guarded
submission. Its output is retained under
`/home/tyler/c5v.nedr163j/origin-qualification/focused-origin.log`.

## December 8 commissioned planning run

Case `a20a4e618685` used tree `a7b0be3cf34c1182525962d27f79c7ba5ae72ba6`,
wheel `1528f074a51fcbf7b6c37a12b7f52399aa6912fcc211023cf28f6f2477d3b09f`
and capsule `f99472469a85da6cad59787f93621a335bbce3cdde453cce9fb5995c8ef3be32`.
Operation `d3880d63bef2458e8e5ef4599f237035` validated test-3 on mount
`1982`. Operation `cd54f505bc1546ffb394a2b411fdb2ba` realized test-4 on
mount `2106`. The first observer timed out. A read-only observer followed
the original operation through its stopped acknowledgment, and the broker
recorded closure of the archive lease. A transient descriptor change refused
the first host check before ACL withdrawal. The complete second survey
passed, eight credentials received `EACCES` at both targets, and four
numbered roles proved private access and enrolled.

Both repository metadata checks reached the configured TLS Hub on port
44531. Two original Syncs received tickets. Stack observations on both
writer births reached the first `check_planner` exchange and subsequently
the decline path. Both writers exited and their coordinators refused
replenishment. The original issuer recorded `requires_exclusive` for both
jobs. The second SQL backup passed integrity and referential checks and
had zero attempts and allocations. Its SHA-256 is
`22f2c02b8655f5c1bb6252e32c1006bf882b527f07799250c03382d6f0a91f77`.
Neither transfer started. The original API cancelled the queued jobs and
confirmed dispatch drain. Preserve the retained receipts and stack samples in
`/home/tyler/c5i.78b514vx/candidate-a7b0be3/installed-run/`. Establish why
the first ticket refresh fails under the installed restrictions before
repeating the workload. Exact terminal protocol replies were unavailable.

The guest gate on the earlier tree `7159dbcb6044c2b7d2945c0e350d20aebbad3826`
finished with 19,744 passes, three failures and 52 deselections. It exited
1 in pytest. The raw log SHA-256 is
`3c4d5918ef9dda0b761dc875e4f6afda6d62cf30a42d8c284ba32af56362b557`.
A generated worker credential matched the prohibited Hub-token pattern
before the provider-registration exercise began. A qualified MCP read
performed a full presentation check where the fixture expected reuse of a
current proof. The inherited Unix listener missed the fixture's readiness
deadline and the child emitted no diagnostic before termination. All three
nodes passed in a separate 30.82-second invocation on that same tree.
Reproduce the fixture inputs and clock boundaries, retain child startup
diagnostics and run the complete strict gate on the final candidate.

Managed withdrawal `ac3ae78fb3f64a1a9889282d4ae4b940` reached its native
stopped acknowledgment and final lease closure. The issuer and broker
retired and the parked owner withdrew test-3. A separate survey checked 44
mount namespaces and 27 network namespaces. It found both designated
filesystems absent. The protected disposition retained 78 evidence files
and the final consistent control backup. Its SHA-256 is
`fa5bc9ae9e8598e7340fd63cbe4eaf681827bf7176abeb4fc76a99e348cef173`.

The guest reproduced the worker-credential failure with distinct synthetic
values. Crossing the storage heartbeat freshness window between the two MCP
calls also reproduced the presentation assertion. That run observed the
change from current to stale. The original gate retained no per-request
freshness trace. The inherited-listener case passed this probe. The parent
made 82 unsuccessful HTTP requests before the real child reported ready.
The original activation timeout's cause remains open. Keep the original
startup deadline, wait on the child's actual listening state, and preserve
the last startup phase when the child fails.

Tree `a2fdb8036e9220d4fe138ba3dc48f646ccb0abea` passed the guest preflight
and all 66 focused cases. Its strict invocation stopped in Pyrefly before
pytest. The private PID 1 witness fixture supplied an untyped stand-in for
the bootstrap inputs to `_restrict`. Its corrected, autospecced stand-in
supplies only the local rule paths. The fixture still invokes real Landlock
and reads both kernel mount tables. Local Pyrefly reported zero errors and
the witness and Hub fixture modules passed 17 cases. The earlier strict
log SHA-256 is
`1f360a54a76e14a8c5c5cea846cb696fab80a4c255f4059ff3f5538ea9f988a6`.

## December 8 installed claim observation

Case `c353e8bec420`, holder `a70629940adc`, ran tree
`dd7e9a1c46876cacdad3f9df652cf388ed374fdd`. The 433 installed package
members matched wheel `1528f074a51fcbf7b6c37a12b7f52399aa6912fcc211023cf28f6f2477d3b09f`
and named capsule `f99472469a85da6cad59787f93621a335bbce3cdde453cce9fb5995c8ef3be32`.
The first observer expired. The original test-4 realization
`8c89f635f73f41b083ab34b0eca2ddb4` subsequently succeeded with its stopped
acknowledgment and lease closure. A disappearing task descriptor interrupted
the first host search. The full second pass qualified 18 host denials across
the two targets. Four seats enrolled. Both repository TLS preflights passed.

Both writers declined their first planning refresh. Writer 0 subsequently
completed planning, reached the original claim exchange and received EOF
before the socket deadline. Writer 1 exited normally. Writer 0 exited with
status 20. Both seat controllers declined replenishment. The consistent
pre-cancellation SQL backup has SHA-256
`04a4b2c1a2e6cde24a5675482daa5993d3b694afc8e9421d253c5ce27c16223d`.
Both original jobs remained queued with zero attempts and zero allocations.
The origin recorded zero transfers and the issuer recorder found zero
successful one-byte OFD operations on the original archive lock. The
original API cancelled the two jobs and confirmed dispatch drain.

The issuer and witness repeatedly parsed the same small kernel tables
while authenticating planners. The witness was in that parser in 43
of its 49 non-listener samples. Measure the cost on the actual bytes.
Qualify bounded reuse of successful immutable parses keyed by the entire
input and parser mode. Exercise changed mounts, malformed input and memory
bounds. Preserve each fresh kernel read, original challenge, peer check
and protocol deadline. Diagnose the final claim independently.

The guest preflight, three controlled regressions and 66 focused cases
passed on this tree. The strict run reported a failing `/management`
authority journey during pytest. Its initial child published readiness
52.29 seconds after the parent opened its log, beyond the 45-second
startup wait. The child and database closed ordinarily with zero requests.
Preserve the full gate and compare the fixture on an idle host after the
installed commissioning load has retired. Keep the existing startup bound.

The read-only validation lookup on the pre-cancellation backup selected
the original successful provider operation `58cb390ab0ff458bb48aa59b6d5a38f0`
for both jobs. The kernel observed EOF 2.81 seconds into writer 0's final
claim read. Preserve the source location of an authenticated planning or
claim refusal in the named qualification issuer so the next case can
distinguish the failing check from a lost reply. Limit diagnostics to the
original capsule's code and bounded fixed fields.

The original controller returned to global mode under drain. Test-4
withdrawal `0ad9864c6e8b404c87412481f74bb705` completed. The broker
retired normally and the parked owner withdrew test-3. The independent
survey found both exports absent across 45 mount and 28 network namespaces.
The protected disposition retained 78 files and its digest is
`74f5ba28eb13fd82a773a6bfc99f8e06abfe4be696850a096b92089a91b1d298`.

The superseded guest run was interrupted in pytest at 19% after its
recorded failure. Pytest fixture teardown raised a `KeyError` before
printing the failing node's traceback. The gate exited 1. Its log SHA-256
is `5cb9daa99cc53d1c4a1b88933d3cfed631356206c93b815585c7a9457e6f5679`.
During the late startup, 30-second guest samples recorded 14–21% CPU steal.
After case withdrawal the samples fell below 2%. On the same source the
isolated `/management` case passed in 47.37 seconds. Initial readiness took
22.99 seconds, reopening took 5.73 seconds, and both original children
joined with exit 0. The isolated log SHA-256 is
`7c9af537ccd9dd0da101c62c7f4901bb1175ba83379978d80513a55f2d85e864`.

On the three captured kernel tables, 240 parses of fresh byte objects used
1.410 seconds of thread CPU before reuse and 0.032 seconds after reuse.
The focused mount, witness, admission and IPC tests passed 227 cases.
The named-issuer checks passed 307 cases before the diagnostic was narrowed
to the authenticated reply boundary. Four targeted regressions passed after
that change. The installed receipts are under
`/home/tyler/c5i.78b514vx/candidate-dd7e9a1/installed-run/`, the stopped
gate under `/home/tyler/c5v.nedr163j/strict-dd7e9a1/`, and the startup
comparison, parser measurements and focused regressions under
`/home/tyler/c5v.nedr163j/planning-observation-hr65wsgo/evidence/`.

## December 8 publication claim and capacity proposal

Case `fe50d7b22cdf`, holder `3ca48cd7d9eb`, ran tree
`37b8633e89c95c72b6e8d4656154591668f793cf`. All 433 installed package
members matched wheel `1407a4714e3360fdb06cebd4079013c77b96cff212bf21e8a307c7b0048d457d`
and named capsule `79314754e3f0b1d8fcba8afe4a5b6c8a6acbc3d256fea793d5cbebb95cd7a7fb`.
The local source guest passed preflight and 273 focused cases. Its full
gate was deferred during commissioning. Both validators acknowledged
stopped work. The managed broker closed its archive lease. The host search
check, twenty host denials, four private credential probes and four slot
enrollments passed. The original kernel observer failed at systemd standard
output setup before any Sync. Its replacement used the journal and armed
before admission, alongside the original inode range recorder.

Both original writers exited with status 20. Their issuer logged an
authenticated `claim_effect` refusal from `job_effect_admission.py:164`
at `job_capacity.py:191`. The enrolled proposal includes the optional
`publication_enrollment` digest. The schema 21 writer and its SQL trigger
require the preparation-only key set. The issuer also recorded distinct
`plan_effect` lock-owner refusals. Preserve those observations separately.
The consistent pre-cancellation backup passed integrity and foreign-key
checks and recorded two queued jobs with zero attempts or allocations.
Its SHA-256 is `3333db4fe39d5def820eba760ceaa834c6d3c42b1b784d7f66abdfc27bb80f01`.
The original API cancelled both unclaimed jobs and confirmed dispatch drain.
The receipts are under `/home/tyler/c5i.78b514vx/candidate-37b8633/installed-run/`.

Qualify a new schema 22 proposal guard with the complete original enrollment
digest for publication transfers and the existing closed shape for preparation
and Verify. Preserve the accepted migration checksums, actual proposal bytes,
allocation obligations and existing guarded upgrade procedure. Exercise the
actual SQLite trigger, transaction rollback, restart, stopped inspection,
backup and predecessor refusal. Then run the strict gate and installed
scenarios against the exact resulting candidate. CNC-005 stays active.

The managed withdrawal, broker retirement and original test-3 withdrawal
completed ordinarily. The first independent survey refused a retained
kernel device number. A read-only inspection found that number on a
transient `systemd-hostnamed.service` sysfs mount. The service exited
normally. A fresh survey used the same protected checker and established
absence across 46 mount and 29 network namespaces. The disposition retained
78 files and the final consistent backup. Its SHA-256 is
`21219a41227992f7354f0c1b2385113a0d8c825f5835f3a05e113349416af418`.

The schema 22 capacity tests passed 18 cases, including the schema 21
insertion refusal, preservation of an occupied allocation, rollback of
invalid publications and stopped inspection after reopen. The real-wheel
compatibility drill under `/home/tyler/c5d.7f5s4u11` exercised protected
freeze, prepare and publish. Candidate wheel
`b4cc21312861beec13bc9341706ff9de3666a58f256321155adc2b1882a5355d`
preserved all 127 application tables, the queued Sync and nine lock inodes.
The schema 21 wheel refused the successor selection with `HFAPI023` before
any SQLite open, socket bind or archive access. The first final observer
expected an empty scheduler with turn zero. The original preimage had turn
one. The corrected read-only comparison verified both retained backups,
the same scheduler row and the single replaced trigger. `verify.log` and
`verify-retained.log` retain the separate results.

## December 8 first installed allocations and payloads

Tree `dfa0fea6ba22d990bab47b2825f0773cd806d899` passed the isolated guest
preflight and 295 focused tests. The strict gate passed through Pyrefly and
documentation alignment and reached 1,950 Python passes. It exited 1 during
teardown of the sibling lexical-containment case. A separate invocation on
the same tree reproduced the exception for all three path variants when
pytest removed passing temporary directories. The reader assertions passed.
Pytest's remover called the module-wide `os.open` trap before fixture
restoration. All three cases passed with default retention. Preserve the
strict log `25c3797a94e52d5a1c263512797678e71fb820d1cd73382cb1542a870c58ae47`
and both comparison logs. Scope the trap to the reader assertion and check
both retention policies before the strict rerun.

Case `f1251752d97f`, original holder `83381f8f5705`, selected this tree,
wheel `b4cc21312861beec13bc9341706ff9de3666a58f256321155adc2b1882a5355d`
and named capsule `3fa893f86c0987b002091c778dbb10cc0ee8237ddb10e1dabe4b271d6ec9fb1a`.
The first profile probe refused a path bound to the preceding case before
making a request. The corrected probe verified the original running issuer
and broker, their registration and zero prior admissions. Original validation
`a9bfda70fb5e44499bd59350fd9d9a35` and managed realization
`838a781066b74251b6fc2d8ff13109eb` succeeded with stopped acknowledgments.
The broker closed the lease, the host search grant closed, 22 host denials
and four private credential probes passed, and four seats enrolled.

Both same-target Syncs obtained allocations. The first job observer expired
while the original jobs were running. The origin completed 4,550,108 bytes
in 70 writes for each repository. The second stream started 19.578773527
seconds after the first finished. Both receipts remain in
`/home/tyler/c5i.78b514vx/candidate-dfa0fea/installed-run/workload/live-origin/`.
Preserve the original jobs and follow them through disposition. For a fresh
pair, configure a lower payload rate in the disposable origin and require
measured overlap using the original clock, identities and byte counts.
Keep the stopped-worker, maintenance, verification and independent-copy
requirements open until each has its own installed evidence.

The protected post-transfer SQLite backup passed integrity and foreign-key
checks. It contains both original attempts and both allocations, with their
publication enrollment digests. Its SHA-256 is
`67db5283986902798a45615db2624937c0936daacad9a1e3ee8454e3431b22f1`.
Concurrent stack observations placed both writers in phase approval while
materializing their joined spools. The source containment module passed all
26 cases under each cleanup policy after scoping its descriptor trap. Three
HTTP fixture cases passed, including the paced complete response and the
short response after the first 65,536 bytes.

Both original writers subsequently exited with status 20. The selected API
recorded `control_lost` for attempts `5cdfdc4b9c4d49c281df210927c24a64`
and `e723f540781c4236843d7bcab6c5b000`. It confirmed dispatch drain and
still authenticated both original stopped worker identities. Both attempts
retained their allocations and staging, including the adopted spools and
receipts. The first publication journal reached `staging_created`, the
second `download_completed`. Neither repository had a published reference.
The per-transaction snapshot SHA-256 is
`b9d5dbe2063fc1f8a97319294de8941cf60cf004d6e0bca99b50040866ddb294`.

An independent joined-publication regression reproduced an inconsistent
final content-read total. The worker had already recorded the spool hash
reads when the cache pass declared only its own bytes. Correct the total
and keep the original worker's strict accumulator. The installed workers
did not preserve exception tracebacks. Retain the earlier first-journal
boundary and the separate refused planner observation.

The seat controllers' automatic observer check refused the qualified unit's
additional `ExecStartPre`. The documented manual observer for the first
attempt then refused its mount identity before its main process started.
The installed precheck embeds a historical test-2 export and inventory.
Preserve both original grants and both designated children while qualifying
the correct observer and an applicable disposition for this held case.

The corrected source passes the joined-publication, worker progress and
execution progress modules together (38 tests). An earlier invocation
passed 35 with three failures under an overlong fixture socket path. Both
invocations retain their own logs. The intermediate tree
`d5d1d00193bd3dc9d4dd6f2207c4266909be0e5e` passed 89 guest tests before
the product total correction. The original case's 433 installed package
members were checked against its wheel. New product bytes require a fresh
artifact identity and separate qualification.

For `f1251752d97f` the first proposed operator step is limited to the
external precheck and its nonsecret mount record. The documented manual
observer keeps its original enrolled fragment, launcher and capsule.
Preserve the original checker
`77d3f99fd190075589ed486888cba8eac0bb5d708486754a44b71db6aa9eaeb0`
and both control stores. The proposed checker
`3b5532853efe0ba07f0177056326c6bf9300d878f864e8b5dc621ab1c3fc5306`
revalidates both mounts, their sentinels and the 36 recorded file,
directory and absence observations for the two original jobs. Obtain
specific approval before publishing the local record, changing that
external checker or starting the corrected observers. Keep the original
controller under drain and retain each authenticated decision. An
unpublished adoption can still require an administrative disposition.
The review inputs are under
`/home/tyler/c5v.nedr163j/held-publication-jp36tfgl/held-case-disposition/`.

## December 8 source fixture lifetime and observer review

Tree `62f736309b5255df7190e7a6caadc2b793de57f1` passed guest preflight
and 104 focused tests. The first focused launcher refused an existing
temporary directory before starting pytest. The retry used a fresh directory.
The strict invocation reached pytest and was interrupted after 622 passes
when a separate comparison reproduced three errors in descriptor fixture
teardown. Its exit was 2 and its log SHA-256 was
`32b04a3210ed9ff1aef41479ad948debb9a493169380ddeb69bb44ed953b6ed2`.
The manager command and executor assertions passed with both retention
policies. With failed-only retention their process-wide `os.open` traps
remained installed during pytest's directory removal. Restore shared
patches before the test directory is released, including when a module
supplies its own directory fixture. Run both cleanup modes and the full
strict gate with the final tree and selected wheel.

The real wheel `b2db1e4a11b8e40a723361cbd61aa26f85974c343fd1b83bacfb00923ef57979`
passed a fresh schema 21 to 22 freeze, prepare, publish and predecessor
refusal on a local disposable selection. It preserved the queued Sync,
127 application tables and nine original lock inodes. The resulting
manifests and six invocation receipts are under `/home/tyler/c5d.0tgm56sa/`.

The installed `f1251752d97f` API confirmed its original identity and drain
revision. Both designated mount IDs matched the original namespace. The
reviewed precheck's 36 path expectations matched the preserved workspace
inventory. The original consistent backup passed integrity and foreign-key
checks. Bundle `3edf2ba5fd66a2dd195ac9afd6b875eacb5a9a2c514ba015617e7aff28fa4676`
contains the mount-record publisher, the proposed checker, the procedure for
both observers and the verified inputs. The local `inspect` step ran. Publishing the
mount record, exchanging the external checker and starting the two enrolled
observers require authority for this case. Keep it under its original issuer.

## December 8 combined component qualification

The strict guest invocation `a752ad67f9294e85ad0b4d80af70b953` on tree
`75ef19fa351409dc67ff9cd2cd38bad6601564d9` passed all 19,772 selected
Python tests, the build, all three installation profiles and the web unit
stage. The wheel matched
`b2db1e4a11b8e40a723361cbd61aa26f85974c343fd1b83bacfb00923ef57979`.
The three-worker combined coverage subprocess timed out after 240,068 ms
and the gate exited 143. Its log records 101 of 103 passing file results.
The final combined report and later gate stages were outstanding. Preserve
log `281173d7b1a87255a95c81ac1c1f116789a8906d753cfae62df856f626845d69`
and the partial coverage fragments. The sampled component window included
29.31% guest CPU steal and zero cgroup OOM kills.

The separate four-worker combined run completed within the aggregate budget.
It reported 5,366 passes and one failure. The replacement retention case took
13,969 ms against its original ten-second limit. The comparison case passed
in 9,776 ms. Its log SHA-256 is
`2d8e1b74a501aba6844b5caa5603b03833654fc192894c191cb3bd607084775a`.
This identifies a per-test failure in the second invocation. The first
invocation recorded only the aggregate timeout.

Both cases passed in a focused guest run. An initial profile captured the
Vitest coordinator, and a later CLI invocation refused its setup option.
A separate worker profile measured 5.27 seconds, including 1.98 seconds
in wire JSON parsing and 0.84 seconds in managed-tag normalization.
Their original payloads still contain 1,280 and 430 repositories. The
comparison and reload use real private reservations in the same store.
The retained worker profile is under
`/home/tyler/c5v.nedr163j/profile-worker2-config-75ef19f/`.

Profile both original cases and qualify the resulting correction using the
real configuration store, full retained evidence and both existing budgets.
Require the complete combined coverage report and a successful strict gate
on the final tree. The original API for `f1251752d97f` still reported both
jobs at `needs_attention` and dispatch draining. Its observation procedure
requires the case-specific grant recorded above. The successor staged against
`75ef19f` has no host reservation.

Tree `423b7d2017a6b74dfd4f859598c9d3f87c7fc014` passed 105 focused web
and 50 focused Python cases. Its 9,983 direct comparisons with `75ef19f`
preserved values, number sources and failure reasons. In the combined run
the comparison and replacement retention cases passed in 2,924 and 6,083 ms.
The wrapper finished within 240 seconds. One indexed repository component
test failed, with 5,369 passes. Its DOM snapshot showed the stale observation
and “Loading selected publication.” The first assertion expected the region
for the completed read. Preserve log
`f6e3cde8a6f7578ff483ae9da57b7d32306fec5e483f05cf9cd4a94cd2115ac6`.
Join the component's original store promise and qualify its loading and
completed states through the real fixture transport.

The corrected component fixture holds the first manifest response, observes
the loading screen, then releases it and awaits the store operation started
by the mount. Its three local cases passed. The run retained fixture digest
and source identity in
`/home/tyler/c5v.nedr163j/browser-retention-8kc70omg/indexed-read-handoff.json`.
For final delivery, the qualified source commit must also match the browser
manifest's `source_commit`. Prepare the proposed commit against the published
working-branch parent. Advance the branch to that object after verifying
the complete gate, wheel and browser artifact.

### Offline installation from wheel metadata

On `423b7d2` the database browser fixture passed all seven profiles. A
separate wheel smoke invocation passed 12 tests and encountered four setup
errors at the same clean installation. The original log SHA-256 is
`9e7be5d00e8b28cba970e2e7cb809ced9be7fd827a8e2549cb2f5ad1c7b12da9`.
A dry run on its retained wheel and interpreter captured the resolver's
missing offline registry data for `httpcore==1.0.9`. Provisioning the base
versions from `uv.lock` populated the guest cache. A second fresh environment
then resolved the same 27 distributions directly from the wheel offline and
passed `uv pip check`. The original error and both installations are retained
under `/home/tyler/c5v.nedr163j/wheel-smoke-423b7d2/`.

Tree `7cb81c01bb8cbe9430ced501ed7d2efe22f0ce46` included the indexed
component fix. Its rebuilt wheel and 9,983 comparisons matched. The proposed
commit `5b5eaeb70f7544c1d7febf8d8cbda435022f52fe` had reached artifact
preparation when the wheel smoke failed on its predecessor. Include the
verified provisioning procedure and captured installer diagnostics in the
candidate for the complete gate. Installed custody remains with the two
original attempts in `f1251752d97f`.

Tree `c7f1f354fecb58458e25c75915e32c133d0040a8` passed all 16 build
tests offline after provisioning. The indexed component's three cases,
105 web unit cases and 50 focused Python tests also passed. Web lint
refused `void` as the type of the two deferred signals in the indexed
fixture. Log `e31439c4d997e73cbec2edc2dedd107d81d586213a7d3f721a46cfe5c1859c11`
retains both diagnostics. The corrected fixture passes `undefined` explicitly
when each signal resolves.

## December 8 retirement of the two unpublished Syncs

The operator authorized the precheck change for `f1251752d97f`. Both enrolled
read-only observers ran against their original stopped attempts. The controller
recorded worker stop evidence for each job at event 10. Both jobs remained
`needs_attention` with an unreleased allocation and an unpublished adoption.

The operator separately authorized retirement of this disposable selection.
The execution record preserves the original authority, 15 permanent unit masks,
worker and transfer joins, issuer and broker pidfd exits, and frozen and final
consistent backups. The issuer was administratively retired. On thaw the broker
refused ordinary runtime release with `native-installed-provider-held`. Its
refrozen, nondelegated cgroup contained one original process and zero children.
The operator's grant covered its administrative termination. Both original
cgroups disappeared and all six case listener endpoints closed.

An ordinary unmount withdrew test-4 mount 2216 under the original archive
flock. Independent observation found its filesystem absent and the original
covered directory visible. The parked holder then accepted its single-use
request, withdrew test-3 mount 2382 and exited. A separate observer checked
46 mount namespaces and 29 network namespaces. The final backup passed both
SQLite integrity and foreign-key checks and matched the frozen database,
SHA-256 `81f02324392fe182158acac240352a4f3cf8530c3c8529892d76edec8288d593`.
The administrative disposition is `6b94846b8db23393468beb4f099c699b26aedd04e36a43236ee249aa78908ad3`.
The production NFS mount remained in place and test-2 retained its custody.

| Original attempt | Open publication | Open Sync run | Last publication checkpoint |
| --- | --- | --- | --- |
| `5cdfdc4b9c4d49c281df210927c24a64` | `856ea196f1334280ace22c587fe30b9d` | `8f2995a896b193b83d6c19908c5bbc1d` | `staging_created` |
| `e723f540781c4236843d7bcab6c5b000` | `076bf79812d348d3b2c1e53ee08eee75` | `cb9ea959644c7a78647d855ad71fc449` | `download_completed` |

Wheel `b2db1e4a11b8e40a723361cbd61aa26f85974c343fd1b83bacfb00923ef57979`
read the preserved files under an isolated, read-only service. Its recovery
planner returned four operator decisions and zero actionable remedies. The
diagnostic exited 1 after serializing the complete plan because its checker
expected a `problems` field absent from the public plan rows. A separate
readback verified the four IDs and decisions against the original stdout.
The evidence inventory covers 36 path observations and 16 preserved files.

Under the published contract a fresh issuer's inventory cannot attribute these
four open journals to its own grants. Compare them against live NFS under
exclusive ownership before any new Sync. Preserve both former allocations,
the staging and sealed joins. Obtain a separately qualified disposition for
the two adopted attempts before the installed workload. CNC-005 remains active.

### December 8 retry observation in the strict gate

Invocation `072fec8d90fd489dbe7dcd4c26389717` on proposed commit
`29fa5209ed06d6f1d0964293b1cd6f711448fcf8`, tree
`8838eca32173acef29ed292dd8c71b43c00bfc7d`, passed 19,772 Python tests,
all three wheel installation profiles, 5,370 combined component tests, the
browser and zoom workflows, indexed reads and durable job reconnects. The
durable retry fixture passed at the root URL. Under `/management` its browser
expected a terminal retry within five seconds of starting observation. Its last
sample showed sequence 9, `running`. SQLite recorded the exact retry
`7dfc266f1c294c279afb7715f95e5dfe` as `succeeded`, with outcome event 10
5.558206 seconds after admission. Its clean worker reported a terminal result,
exited zero and joined its threads. The last browser sample captured no
observer failure. The full command exited 1 before the database-browser stage
and final wheel smoke. Log SHA-256 is
`4a9c720e3ed232e8453eedda0faa4d05ee9deb9461092bfe2d2239c9591903f6`.

The fixture control starts the worker asynchronously. Its reply only proves
thread creation. The UI assertion currently includes process startup,
execution, reconciliation and browser delivery in a single five-second window.
Join the owned retry as a separate prerequisite while the real browser is
already observing that job. Verify durable outcome and browser delivery for
the same ID with the existing deadlines. Keep each invocation's original
lifecycle evidence. The planned successor had zero host reservations when
this source gate stopped.

## December 9 source gate and installed supervisor refusal

Commit `0257ff038a10a46ff4056a461c92c38e4df2c622`, tree
`1d11e8ba91d0d20df74d544b88b956ce6ae71c59`, passed
`scripts/check.sh --require-web --with-build` in the provisioned source guest.
The log SHA-256 is `fbf9a8607c23884f507f89c3fb47ef14348ed6937c46e3ce3ae0b61cdc2f7164`.
The run passed 19,772 Python tests, 5,370 web component tests and the final
wheel smoke. Its wheel SHA-256 is
`b2db1e4a11b8e40a723361cbd61aa26f85974c343fd1b83bacfb00923ef57979`.
This result amends the dated gate summaries above.

The two unpublished attempts in `f1251752d97f` received their approved
administrative journal disposition. Case `7ff1c09cc824` subsequently reached
the reference commit range without a publication acknowledgment. Its two
unpublished attempts also received a case-specific administrative disposition
after physical retirement. Its journal receipt is
`04087c4b14c4e44f82b381cf48b3d1b635f65548ee5a32b72d420fd7f162243b`.
The installed planner returned an empty plan and an independent observer
confirmed both filesystems absent before the next reservation.

On December 9 case `978cf51b3a3d` validated both targets on that wheel and
capsule `a4c3836ee3e6746bbbb0386fb58aea214c04fdfbf98aec6fde7902aec839285c`.
Its first Sync, attempt `eff7d66337474bb0947426498a49a6e3`, lost the
supervisor's reply during target inspection. The peer closed the socket
before replying to the slot's approval request. The retained SQL stop proof
covers the original worker and descendants. SQL retains one allocation,
zero leaf enrollments, zero attempt transactions and zero recovery decisions.
The controller drained and the operator cancelled the unclaimed second Sync
through the authenticated API. Preserve the original records and physical
evidence through disposition.

A separate real-kernel check on the writer showed that unrelated flock churn
can omit or duplicate a continuously held grant in the global lock listing.
The original descriptor's lock record was present at each captured omission.
The installed trace identifies the failed exchange. Attribution to a particular
supervisor check remains open. Require a new positive observation of the
original exclusive owner after an inconclusive listing, immediate refusal of
contradictory ownership, and bounded refusal when proof stays unavailable.
Qualify the updated source and installed workload separately.

## December 10 lock-candidate gate failure and case disposition

The staged lock-observation candidate is commit
`09c1db6712d07af976e987ae8aedbd68204920e8`, tree
`05f7cad05f0867d2b71862b09a4035892ed5bafc`. Its source preflight and focused
lock/publication run passed 39 tests. Wheel
`423abde076119ac3a7c8bf503fe1e86162d10205deef1c4864215d2778190002` and
capsule `856ad164f04712d7434fece89bd10d9726559d1cb49238819b4ba1eb9b5c7fe6`
bound that candidate.

Strict invocation `dbb880aa18ee44f5b9c2b9bb19437b25` reached the Python suite
and exited 1 after 19,778 tests passed and one failed. The failed case was
`tests/unit/test_storage_provider_failed_realization_actor.py::test_cleanup_gate_then_stable_absence_publishes_original_worker_observation[residual-descriptor-validator]`.
The child exited 1, but the test asserted only its status and omitted the
captured stderr from the failure. The exact child diagnostic is therefore not
available from that invocation. The gate did not reach browser components or
the final wheel smoke. The log SHA-256 is
`337347f6582f39e1153e2e4d4f9ef2bcc3e255d8ca2197e3a899b4c42b97af6f`
and the runtime receipt SHA-256 is
`e250b96f41fe623eee4b3b326b175c0d5779acae25aec524f69ba8793215596c`.

The same case passed in isolation and the complete failed-realization actor
module passed 17 tests in the provisioned source guest. That narrows the
failure to a cross-suite or environment condition rather than a reproducible
actor regression. The regression now includes child stderr in its status
assertion. No attribution to the lock-observation change is established, and
the strict web/build gate remains required on the final candidate.

The previously stranded case `978cf51b3a3d` is permanently physically retired.
Its final request is
`72854b2f3cac915b27f7daa265c491ac781cc124b53b10d36658dd56ea43b4f3`
and its scope is
`ead101961cd2dd91a8d30e81502037c51f2e64aff1ea167172234d7db31fd8a3`.
The authority record is
`298708f5304c77c56a11129357fd0d8af3c51d1cbdd1652368c1fb845b1fb4dc`.
The superseded pre-amendment request hash
`16e5f2c1e39c7cce5b2bd866ea2c7c34140dd6086bb5a8be9831db265e46e7b5`
and both failed preflight surveys remain preserved.

The case boundary records 20 unit identities, including the two failed
reference-diagnostic services. Sixteen admission units were permanently
masked. The issuer, old broker, effect witness and two role supervisors were
fenced and retired with their original cgroups absent. Test-4 was withdrawn by
one ordinary unmount under the original archive lock, inode
`[64768,348521866]`. Test-3 was returned exclusively to the original parked
holder, whose receipt is
`79649224b0b6fdb7e65142d70cf0289dae3b76f552dc8bc3b01027efa689612b`.
Independent surveys found both designated mounts absent across the inspected
namespaces. Production and test-2 remained mounted.

The final SQL image remains `0161b1ad7f2551d1c73035ea11fc3269876f7930d21651c065763d662df3bdda`.
It retains cancelled job `7b8c1f3b800648c0b99dfffbbf06030e`, attention job
`a38c8eb214cb41388d0d32a04e549f7b`, allocation
`eff7d66337474bb0947426498a49a6e3` as unreleased, zero attempt transactions,
zero recovery decisions and zero capacity retirements. Seven holder journals
remain preserved. No administrative journal write occurred. The original
archive and holder lock inodes remain in custody as evidence.

The disposition is
`23a9b4eccf1880e6e053c4320d1e1401afd38b6716672636c24c1cc1a6afe1ea`.
The independent verification is
`b3d7423bbf0f848c236fb20d6e2a8715ff25493af2c407a276b177901533bb58`.
The retained execution bundle is
`/var/tmp/hfcache-978cf51b3a3d-retire-978cf51b3a3d`, with case-control
snapshots at the observed, frozen, retired and final stages. CNC-005 remains
active. The old installed case no longer blocks a successor reservation, but
the final source gate must pass before that reservation and the remaining
installed workload continue.

### Final source qualification

The amended final tree `467d3b7741789f8725f7629fdcc4bb347acef961` passed
`scripts/check.sh --require-web --with-build` in the provisioned source guest.
The run exited 0 after 19,779 Python tests, 5,370 required component tests,
16 browser tests, the indexed/database/job fixtures and the final wheel smoke.
The wheel SHA-256 is
`423abde076119ac3a7c8bf503fe1e86162d10205deef1c4864215d2778190002`.
The log SHA-256 is
`261067bc92aa93e9e425c0aadfa23b95b5fbc5d5ef8d7228d238698eb0ce9898`
and the runtime receipt SHA-256 is
`c13f5be53e2f1c2ef2c05b30ac3e12421387140405d800008c2705cc02ff20ec`.
This result is bound to the qualified implementation tree. The remaining
CNC-005 acceptance is the installed workload on a fresh exact-artifact
reservation.

### December 10 qualified delivery and successor reservation

The successful strict invocation ran on exact commit
`9f1c32fefe150ae0ca14ecd6f5350a7f199ec692`, which was pushed to the
CNC-005 working branch on GitHub. The separate tree `65b75d71` contains
two additional agent-record changes and has its own validation invocation.
Case `3b1acf051a45` uses the exact pushed source tree, the wheel above and
base capsule `856ad164f04712d7434fece89bd10d9726559d1cb49238819b4ba1eb9b5c7fe6`.
Its named issuer capsule digest is
`5aee7432efadb3e8c1f236cf9cdfadaa60683e9f992f353dc797fce7f998d44a`.

The writer revalidated both export rules and independently confirmed both
designated mounts absent before reservation. Reservation, seeding, and the
installed actor and role preparation passed. Preserve the exact rendered
driver bundle `51191ae9619a42de2aee422630cbafbdd19ae65f0f57c05e2bc2abf35b42dbf9`
and maintenance bundle `a4f33ac7bb849e102fb879a86d44f39efb47449d9e743f0afc3ed768e16a4080`.

Test-3 validation `2482fd1a7348488f953b1ff17c30be8f` acknowledged durably
and closed its original archive lease. Test-4 realization
`58dd0e5cffe0427091c947d21096b135` outlasted the first fixture observer.
A subsequent authenticated read followed the original admission through
its durable stopped acknowledgment and closed lease, with the same broker
and reservation retained. The lease-closure observation exited 0 and is
retained as `installed-run/observe-managed-archive-lease-closure.json` in
the case's rendered harness directory.

Two live host-search closure invocations refused before ACL withdrawal.
Their receipts are `installed-run/close-host-search-after-retirement.json`
and `installed-run/close-host-search-after-fd-churn.json`, with their matching
stderr retained. Both encountered disappearing descriptors in live threads
of the earlier serialized NFS fixture. A separate read-only ACL check then
confirmed the named issuer grant was still present and the original broker
and holder were still active. No workload was enrolled or admitted after
the refusals.

The local observer amendment pins each inspected handle before reading its
path and mount ID, then permits bounded reinspection of the same task on
descriptor reuse before pinning. The focused live-process regression
passed. The amendment remains unapplied to this case. On resumption,
preserve the original observer and receipts, bind the corrected observer to
the same case and qualified artifact, and establish actual host denial and
private role access before enrolling workers. Installed workload acceptance
remains pending.

### December 10 host-search closure and workload admission

On resumption, the protected observer
`case-close-host-search-pinned.py` had SHA-256
`dbb83ed119240cae5668b558914b48dc79d49a6f07603a9a4eefbc16a55d9a96`.
Its render inputs are bound to the original protected case API, issuer capsule,
reservation and exact installed wheel. The live invocation exited 0. The
`closed-host-search` assertion digest is
`8ed379f3f0d172eeb2947ff30ddee31090ffab59d0200fc114d46a9883632aaf`.
Both earlier refusals and the original protected observer remain in custody.
The case still uses the product installed from `9f1c32fe`. Only the
commissioning observer changed. The immutable observer supplement
`85f04aa8c49f29e9d45df66da862dff6322049e27ad40de9b1a9aa6fb8a0ac9e`
contains its source, rendered bytes, original inputs, and receipts linked to
the original driver bundle.

The read-only recovery view gave the same digest on inspection and publication.
The private role probe verified both targets in the four existing worker
processes and host denial for the scoped credentials. Two writer and two
verifier seat enrollments then succeeded. The signed kernel recorder armed
before admission. The original target admitted Sync jobs
`5cd57c8f5e6a44acafaad332093bb2f4` and `9a2f2dc2ae7f4f19b4fa75abe850d3d7`.
Admission receipts show queued jobs. Required measurements and terminal
outcomes follow those same jobs.

### December 10 installed control loss before publication

The admitted jobs' complete Hub responses overlapped for `147542492736`
monotonic nanoseconds on test-3. Each response carried 4,550,108 bytes.
Both jobs then reached `needs_attention` with `control_lost`. The original
writer slots exited with status 20. The qualified kernel trace contains
no target commit-range transition for either repository. Its raw SHA-256 is
`42fc1d79312d3cd0255a81195b8d9c1c7f656a4331fdc641cf00d5a4024d5af2`.
The acceptance runner stopped before cross-target Sync, Verify, maintenance,
fault injection or either independent consumer copy.

Attempt `d96b71fd352c4bc5a6a7376a4e047cf3` has a closed spool and joined
transfer and hash receipts. Its preparation receipt is absent. The typed
receipt and frozen plan compare successfully on protected copies of the
retained records. This comparison produced no live receipt and establishes
no authority to resume. Attempt `73f03736fe9f410893933443b7524571` has a
4,194,304-byte spool and a confirmed transfer leaf without a join receipt.
Both selected NFS repository paths lack the expected publication references
and manifests. The physical snapshot digest is
`2a89254c439187b7e83cef5da7203e4a234ffa0b0f7b172742c77d2e1de4f304`.

The automatic recovery observers launched under the original enrolled units,
reported both original target projections, and exited with status 20. The
consistent control-store image
`637c0cc2738d1d13a9acbabca321ed314986b75aefe8ca178ff29693546a32ed`
records worker stop evidence and two unreleased allocations, with no recovery
decisions. The original authenticated controller confirmed scoped dispatch
draining. Preserve the original actor and both mounts while disposition is
unresolved.

The available logs do not identify the native exception or the affected
control exchange. Add bounded local diagnostics for a native worker, its
supervisor and recovery observer, and for authenticated refusal paths in the
named fixture issuer. Log the exception class and package source locations
without grant contents, raw exception text, or credentials. Keep connection replies,
ownership checks and hold semantics unchanged. Qualify the observation
before attributing the failures or repeating workload admission.

The separate plan-only strict run on `20430567cf15fa9d990b4f404a74b08b84c32d04`
was superseded to make the source guest available for the amended candidate.
Invocation `6ca0c57e02fd4d9ea8999fdcb493b249` passed static checks, then
received an explicit interrupt during pytest and exited 2 after 7,144
passing tests. Its retained log SHA-256 is
`415763b4b1fa9292cfde2941115418d170c85b774e9ab08c6ed0149839968dc9`.
This partial run does not replace the complete strict run on `9f1c32fe`.

### December 10 stopped-attempt disposition preimage

The consistent backup of case `3b1acf051a45` contains the original stopped
events at job sequences 60 and 61, two unreleased allocations and zero
recovery or retirement decisions. These events postdate the earlier
sequence capture. The first disposition preimage invocation refused on that
sequence difference. The subsequent capture retained the SQL backup
`5e42b8158b0ff0928d7a40ebff6f493df5979dac01f4d454f28a289bffea878f`
and protected inventory
`4d1efb33cc42a07fffd43a572f2054b56585a7e5c85e33484eb62dac4d63e7b0`.
The inventory covers both operation stores, provider and parked-owner
journals, case fragments, lock identities and both mount views. The
namespace survey covered 56 mount and 38 network namespaces. It found the
parked owner holding the selected NFS reference and found lock references
in the parked owner and the issuer. Its receipt digest is
`ed5a3e58c142452ce796bf5b9274f0260122879cd0bec2613fab7c973dca5284`.

The original installed recovery planner returned four `HFTXN004` blocks
and zero actionable transactions. Each attempt owns one publication
journal at `staging_created` and one Sync journal at `journals_reconciled`.
The protected workspace copy includes the original journals, payloads,
plans, closed spool record and both empty staging trees. Its inventory
digest is `d131f5cc70486ea8de005bffe21de4b5a4bfeb8f4e0d89871e39523b7f8f8b64`.
On copies, recording publication failure first and then Sync failure cleared
those four blocks while preserving the original journal images, staging and
SQL. The separate verification exited 0 and retained digest
`4295b3df5333ef65ee3a8d04e81cd003a074b8bb83514b13c53cdd5af48a4236`.
The copy postimages explicitly identify a local qualification. A live
disposition requires separately bound postimages and current physical proof.

Case dispatch remains draining with the original issuer, broker and parked
owner alive and both designated mounts present. Live executor retirement,
ordinary withdrawal and journal disposition are pending. The source guest
is independently running the strict gate on diagnostic commit `0ada247b`,
tree `0ae6128d`, invocation `45699e07227a4d6197e1c9319de53edd`.
The previously qualified product `9f1c32fe` remains the installed artifact.

The targeted test-3 and test-4 share audit exited 0 with output digest
`10feb727032d182ead0b81c5df90ca6bd418a56d6bf2f96df0178504ecee5076`.
The December 10 journal timestamps confirm that both workers reported the
`control_lost` drain and exited before their recorded lease deadlines. The
controller translates a worker drain into that attention reason. The initiating
exception remains unknown.

The execution system retains case-specific disposition request
`4fbf962df78b92b0b6eff4cc851f8dd569357b3cbadf1ae8c509d74cb6af39d3`.
The request binds the scoped fence, identified original units and cgroups,
their retirement, ordered ordinary withdrawals, and subsequent journal
disposition under exclusive custody to their captured identities and
preimage digests. The request is pending. No live action under this request
or new workload admission has occurred.

A read-only audit query for the worker exit interval returned no matching
AVC, USER_AVC or SECCOMP records. Its retained receipt digest is
`92ad1a1bcd0196aceb6d86c8de3afa09ac9126e0a872633e5f8c769e542690ec`.
The query covers recorded denials and cannot locate the originating
application exception. The clean local capsule build checkout is pinned to
`0ada247b`. Only the wheel collected from its successful strict invocation
can feed the staged capsule assembly. No capsule or source delivery
qualification has been claimed for this amendment.

The retained installed driver, standalone maintenance and host-search
supplement archives were reopened and verified against their original archive
digests, manifests and all 33, 15 and 34 named member hashes respectively.
The installed driver retains the interruption and consumer scripts. The
maintenance archive retains the separate maintenance and consumer acceptance
drivers. These are reproducibility assets for the next reservation. Installed
acceptance still requires running the scenarios on that reservation.

### December 10 physical retirement of `3b1acf051a45`

The operator approved `4fbf962df78b92b0b6eff4cc851f8dd569357b3cbadf1ae8c509d74cb6af39d3`.
Fresh export, namespace, planner and consistent-store checks passed. The
original units and Hub were fenced. The original Hub, writer, verifier and
witness exited through ordinary service stops. The issuer did not complete
ordinary shutdown and its sole original frozen process was retired under the
approved administrative fallback. The broker refused ordinary drain with
`transport-unverified`. Its original cgroup was refrozen and its sole process
was retired after the separate custody check.

Test-4 withdrew ordinarily under the original archive lock. An independent
survey confirmed test-4 absent before passing the one-use request to the
original test-3 parked owner. It withdrew test-3 ordinarily. The final survey
checked 52 mount and 35 network namespaces and confirmed both designated
mounts absent. The physical disposition digest is
`733e2df8e25af39349440200da1faa2b37ec2e148dc67bff42742c6d97cccfb3`
and the absence digest is
`e71a760d9ade4e500e1fcf9ddcabfee6bccaca5d56a599665b190bb621042e69`.
Protected execution records preserve the Hub mask and frozen-backup refusals
and their corrections. Both original jobs and unreleased allocations remain
in the original SQL. The physical retirement performed zero archive journal
writes. The approved journal disposition requires a separate fenced test-3
custody window and fresh original-byte checks.

### December 10 administrative journal disposition

The fresh read-only export audit and independent absence survey passed before
reserving `7ead7b4564d7` with holder `e612de3d21cc`. Thirteen admission and
activation units were masked before the test-3-only park. Its independent
inspections agreed on the same archive UUID, export, FSID, live mount and
custodian, all four journal preimages, the original workspace bytes and the
absence of publication objects. Both found four `HFTXN004` blocks and zero
actionable entries. The original control store still showed two unreleased
allocations and zero recovery or retirement decisions.

Under the sealed exclusive custody, the approved disposition recorded two
publication journal failures followed by the owning Sync journal failures.
The independent readback used the installed wheel-matched interpreter,
matched all four postimages and found zero actionable or blocked entries.
The live ledger receipt digest is
`33eb687d316bc3d7867874b58734b38dacb6b4673d9c9ded0922a4238e600e3c`
and the independent verification output digest is
`3e7f6706278d45f0b729a4dbc77a3ac0154893747819401c8d746ac36190dd5f`.

The recovery-only holder withdrew test-3 ordinarily and exited. A fresh
namespace survey confirmed both designated exports absent. The combined
disposition and handback receipt digest is
`5d0b8372d3531fbe66a01f3d77b8307cb10ee1b1730b5689207c3e4ccdd2091c`.
The protected immutable bundle digest is
`4cc24c059f0c89732bbdc749edfc9a030937b747be46deb953499cf3d7d54ddb`.
The case executed no workload. The diagnostic source qualification must
finish before the exact candidate enters a new installed reservation.


### December 10 diagnostic source qualification

On the isolated source guest, `scripts/check.sh --require-web --with-build`
exited 0 on `0ada247b037b95b8773263765662f6d18a419d8f`, tree
`0ae6128dd562aa8c39b474f636b61f62dfbfa5d4`. Invocation
`45699e07227a4d6197e1c9319de53edd` ran from 16:12:59 to 20:23:25 UTC.
The run used cached locked dependencies, the pinned Playwright browser cache,
short runtime paths and four Vitest workers. The complete gate passed static
and documentation checks, 19,781 Python tests with 52 deselections, all
required web stages and 16 installed-wheel smoke tests. Its log SHA-256 is
`987aa93939704bd1c81cae6af9655fecc8234cb7aa0e5987fa01e5ad2920a8cf`.

The collected wheel SHA-256 is
`2597b59d71ed2741fab09975025254ea904bed4537fc9a0037502570cdf3c548`.
The retained installation capsule receipt binds that wheel, the source tree
and the gate log to capsule digest
`80740a03592fefe9f2ebe6e7a1e54d490bcc2dbcc80485fb105fbf8d2c9d2435`.
These artifacts qualify the diagnostic source. The successor installed case
still requires fresh export and absence checks, followed by publication,
verification, maintenance-conflict, interruption and independent consumer-copy
acceptance. CNC-005 remains active.
