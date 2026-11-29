# CNC-003: Implement scoped conflict ownership and safe claim recovery

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 4: Controlled concurrency](../2026-11-10-plan-controlled-concurrency.md) |
| Depends on | [CNC-002](cnc-002-isolated-execution-contexts.md) |
| Owner | Stage 4 scoped ownership, Astra with ultra reasoning |

## Outcome

Coordinate target/repository mutation without using an expired lease as a substitute for stopping a writer.

## Required context

CNC-001/002; local lock implementation, target executor lifecycle, durable attempts and restore epoch rules.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement target-owner and repository-mutation guards with a documented acquisition order and cross-process local ownership outside NFS.
2. Bind durable claims to job/item/attempt/epoch and target identity; enforce resolved-SHA active deduplication and conflict rules before side effects.
3. Require joined/terminated owned producers or stronger actual fencing before releasing scopes or reassigning conflicting work; preserve uncertain holds.
4. Reject stale completion/progress/publication requests and revalidate ownership at effect boundaries. Do not perform network/file I/O inside SQL claim transactions.
5. Add a protected transition mode so old global-lock executors and new scoped executors cannot run concurrently; preserve existing lock inodes during handover.
6. Keep unsupported broad maintenance scopes globally/target-excluded rather than approximate safety.

## Acceptance criteria

- Same target/repository mutation is exclusive across processes, including different branch aliases and SHAs.
- Independent scopes can be claimed without retaining a long DB transaction.
- Lost-heartbeat and stale-worker tests cannot produce two active conflicting publishers.
- Mixed legacy/scoped execution is refused until a proven drain/transition.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update ownership/recovery and transition instructions with proof requirements. Remove wording that treats timeout or observer stop as executor termination, wherever it remains.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

| Layer | Observed result |
| --- | --- |
| Unit | Real SQLite and Linux lock checks cover equivalent repository spellings, independent epochs, grants, frozen target/worker identity, held admissions, original FLOCK continuity, grant replay and exact release. See `tests/unit/test_archive_scope.py`, `test_scoped_job_schema.py`, `test_scoped_controller.py` and `test_job_worker.py`. |
| Integration | The selected two-process fixture retained two independent claims and the original lock through expiry, duplicate callback, surviving child, lost acknowledgement, stopped recovery and drained handback. See the frozen-candidate receipts below. |
| Functional | The third same-repository request reported `repository_busy`. The original stale worker received no acknowledgement. Recovery waited for the original nondelegated unit and exact durable reconciliation. The legacy peer stayed busy while scoped ownership was live. |
| Documentation | The alignment check validated 244 human documents and 44 helpers. Scoped custody and recovery use the existing operator routes. The frozen schema19 wheel and the new wheel exercised the documented preimage and upgrade workflow in a disposable selection. |
| Repository gate | The full final package gate passed 19464 tests with 52 deselected in 8971.27 seconds. The wheel passed its three locked installation profiles. Failed and superseded runs are recorded below. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated 2026-11-29 after the independent CNC-002 package gate. The serial
control and original-flock custody remain in effect. The first change is
the protected handover and scoped claim contract under decision 184.

### Integrated qualification before the package gate

Schema 20 starts in global mode. The first 19 migration checksums match
the accepted release. The protected native transition holds the original
archive flock, stops new admission and establishes a controller-incarnation
binding. A new executable cannot revive the saved mode merely by reopening
the database or original inode.

The selected SQLite and Unix-role fixture ran from
`/var/tmp/c4.i2IkZE/c3-integration/run.py` against the reviewed source
at `/var/local/c4.i2IkZE/c3probe2`. Two actual peers on different repos
obtained epochs 1 and 2. A distinct branch request on the first repository
received `repository_busy`; the serial peer received `busy`. After heartbeat
expiry, the original peer retransmitted the identical Started message.
It received no acknowledgement and none of its SQL sequence, state or
deadline changed. Its original unit stayed populated by a surviving
descendant after the worker exited. The replacement could proceed only
after the child stopped and recovery recorded the disposition.

The same run deliberately lost a successful native SQL commit
acknowledgement for epoch 3. The claim was durably sealed at sequence
zero, and the worker received no grant. Its positively stopped unit and
exact SQL recovery record permitted a later retry. All three attempts
reconciled under the original owner. The return to global mode left the
publication map and original flock inode intact and closed every native
actor. The SHA-256 of `c3i6ec27a7456/result.json` is
`81b6b3f42524d072a5b70ed9e5121f2aeb3fa408d063280b5c021aa835fa78f2`.
The provider registration transport and NFS observations in this local
fixture were supplied by the harness. The selected SQLite owner, role
sockets, pidfds, nondelegated cgroups and conflict locks were real.

The local repository tests additionally killed an actual selected
controller while it held the original flock. The empty abandoned mode
refused handback until a fresh protected fence included that controller's
birth identity. All five queued jobs and each original lock survived.
Eight controller, kernel exclusion and native schema tests passed in
28.02 seconds in the initial combined run. These exercises grant read-only
preparation. No transfer or publication overlap was enabled.

### Frozen candidate and compatibility

Tree `61eb5e5ff896460e2453f759587a1271ffaacdde` includes all product
and test changes. The following cases used that tree. Paths beginning
with the run directories below are relative to `/var/tmp/c4.i2IkZE/`.

- From `/var/local/c4.i2IkZE/c3-final2`, the native command
  `rtk env PYTHONDONTWRITEBYTECODE=1 /home/tyler/Projects/hfcache/.venv/bin/python -B /var/tmp/c4.i2IkZE/c3-integration/run.py /var/local/c4.i2IkZE/c3-final2 > /var/tmp/c4.i2IkZE/c3-integration/final2-diagnostic.log 2>&1`
  exercised claim epochs 1, 2 and 3 and retained a fourth queued job.
  All four original units and the provider observer exited cleanly.
  `c3-integration/c3i52459363df/result.json` has SHA-256
  `74cca695367cc6d055bc7ae39493f8ae07e1a3aa7cd4a98aec334ed16afa4b6a`.
  An independent replay verified the closed selected database and wire
  evidence. Its SHA-256 is
  `e15aba588502364775b7ec9addc3868e960516691f0e162a8f3ebb58f852a083`.
- The independent offline wheel build produced SHA-256
  `747187446598a515aa11c2213b60c22d7d58645b47ce023d3dfab96a25af5318`.
  All 385 package members matched. The schema19 cutover fixture ran
  `db19.hpn3it/successor.py` with `qualify`, `freeze`, `prepare`,
  `publish` and `audit` on its original selected database. Each exited
  zero. The schema19 verifier accepted its own preimage and refused the
  schema20 selection with HFAPI023 before reaching SQLite, a listener or
  the archive. All 113 pre-existing non-migration tables, the first 19
  migration records, two successful jobs, the queued Verify, its epoch
  high-water of 2, both physical publications and nine original lock
  identities survived. Schema20 added three tables and selected global
  mode with no active grant. The final manifest is
  `5ef2c306ea5aa315c7f76e69782647311cf94308609a134c392a82311236af14`.
  `c3-release-final2.Rfgmri/{steps.json,independently-verified.json}`
  bind the commands and observations.
- Six fresh predecessor migrations (14 through 19) passed in 253.66s.
  A previous focused process straddled the addition of the protected
  predecessor-publication field. Its schema14 run refused the mixed model
  after sealing the preimage. The original failure is in
  `cnc003/issuer8.log`. A frozen independent schema14 execution passed
  and the historical strict model reproduced that precise refusal.
- The first package gate on tree `01a2d4dd406f6b3a916537f2f9576bfd7f4c46e3`
  found two new test assertions unpacking the old fixture return shape.
  Its receipt is `8/result.json` with SHA-256
  `60ca0662357f73c7ad1936b3c1238f4843c3b0f56839b9db934d527e50b4a284`.
  The fix changes only `tests/unit/test_scoped_controller.py`. Both
  independently built wheels were byte-identical. All three handover
  tests then passed in 67.87s, including an actual controller SIGKILL.
- A separate schema16 rollback/retry test on the second candidate
  preserved both original provider rows and successfully protected,
  upgraded and published its selected database. Its final catalog check
  still expected the schema19 global index and trigger definitions.
  Direct comparison of its two retained images identified exactly one
  dropped index, twelve changed definitions and thirty added objects.
  The corrected assertion checks the complete changed and removed sets,
  the exact SQL for the scoped additions and replacement, and both native
  schema validators. The original run finished with 17 passes and one
  failure in 374.36s, with six predecessor cases run separately. Its log
  is `cnc003/postrelease-m10.log`. Run 9's scoped stop receipt is
  `9/migration-test-stop.json`. The repaired test passed in 18.67s.
  Run 10 tests tree `34eabde26eca6067910c707c9730b365da7b024a`.
  Its only changes from run 9 are the migration test and this task record.
- The run-10 candidate repeated the native two-worker exercise and took a
  selected online backup while both independently acknowledged attempts
  were running at epochs 1 and 2. After recovering epoch 3, draining every
  worker and handing back the original flock, the case froze and restored
  the earlier image and retained all nine original lock identities. The newer image
  retained all three stopped attempts. The restored image held all four jobs,
  retained both original grant rows and callback histories, kept the
  high-water at 3 and issued a fresh paused execution. Its active grant view
  was empty. Six acknowledged messages survived exactly. Both former workers'
  next sequences failed the native admission trigger in an in-memory copy
  of the verified held image. The three backup manifests and independent integrity, identity
  and row comparisons are in
  `c3-live-restore/c3i62c6a12cfc/restore-verified.json`, SHA-256
  `9221a1b4821e31f56bc5f808ad770cc6ca15836458cf372103294994a33a762e`.

- Run 10 passed all 26 database-upgrade tests. A later exact-capacity
  schedule test failed when its fixture measured the schema14 budget and
  set that value as the complete current budget. On the preserved database,
  the fixture counted 8,478 bytes and the selected writer counted 10,526.
  Both schema20 singleton rows contributed their contracted 1,024 bytes.
  The real writer refused admission with HFAPI005 and created no decision.
  The original two-value test reproduced one failure and one pass in 4.79s.
  The fixture now measures the actual selected schema. The same two cases
  admitted one job at the exact ceiling and refused it one byte below in
  3.45s. Six independent read-only image comparisons, including the original
  gate failure, are in `cnc003/schedule-budget-evidence.json`, SHA-256
  `c5723150cda17793620b0fae8e63b42141ecf23763915ea2ee9693dcc567d075`.

  The companion storage-admission test now isolates the cost of its frozen
  storage scope against the selected budget while retaining the original
  schema14 charge check. Both of its cases passed in 4.03s. Run 10 was
  stopped after its preserved native test failure and independent reproduction.
  Its original unit and checked source are recorded in `10/budget-stop.json`.

- A controller-loss diagnostic observed two running preparations and one
  queued job. The original archive flock became available after that
  controller died, with both workers and a descendant still alive. The
  replacement refused the old worker's report, scoped dispatch, recovery
  and handback. Its active-grant view was empty. The diagnostic failed
  because it expected that view to retain two entries. Read-only comparison
  of both saved SQLite images confirmed two original grant rows, two
  attempts, all three jobs and six messages with every column identical.
  The claim high-water stayed at 2 and the handover hold stayed set.
  `c3-nonempty-crash/c3kb62beec225/snapshot-review.json` has SHA-256
  `d94086149a71381b747ac88f8218c19666f733fc94969a94d72a44acad060971`.
  The failed case supplies no successful post-crash handback. Independent
  physical exclusion through custodian loss remains a prerequisite for any
  delegated transfer or hash. The Jobs, Server, Architecture, Operations
  and Recovery guides now distinguish live scoped custody, ordinary serial
  reconnect and the durable hold after a scoped controller dies.

- Eleven additional release and recovery tests passed in 372.74 seconds
  on tree `3a8dfd20f8203c32684f79614d6dd144e98f843a`. The comparisons
  covered direct 18→20 and 19→20 upgrades, the 18→19→20 release, scoped
  restore holds, the original provider checkpoint and exact two-target
  artifacts. The complete command and log are `k.s0xB/command.txt` and
  `k.s0xB/test.log`. The log has SHA-256
  `eec78fee970a515f18a0da60f0be3fc2b38e046befc42f083801f8aa08d17ee9`.

- Run 11 was superseded after the controller-loss recovery guidance changed.
  Run 12 on `aa73ad97a8c6df92599c5a1a8d8a6ab9670a1498` passed the repaired
  schedule admission tests. At 60 percent it exposed a missing test import
  path in the spawned controller-loss fixture. The `pytest` console script
  discovered the parent under importlib mode. Its fresh child could not
  import `tests` and exited before registering a controller. In the original
  and a separate reproduction, SQLite contained five jobs, zero controller
  incarnations, global mode and a clear handover hold. The console reproduction
  failed in 82.79 seconds. The test now gives its child the test package root,
  closes the parent's copy of the child pipe after spawning and joins the
  actual child on all paths. The same console entry passed in 25.54 seconds,
  including the locked original, its SIGKILL, refusal before a fresh fence
  and return to global execution. Exact commands are `c3rr/command.json` and
  `c3rg/command.json`. The original failure and both image grades are in
  `cnc003/spawn-console12.json`, SHA-256
  `90d2319b976dd9e379244e0421c4a2ce3c1f0d20469db16b50d545e9fe758877`.

- In the globally serialized NFS control `956d8fb9c466`, two exact Verify jobs
  each read a 30-byte object with zero findings. Two Sync jobs each downloaded,
  hashed and published 14,444 bytes. Both reported HFWRN011 for supplemental
  metadata. Their transfers were separated by 71.439698374 seconds. Two
  independent readers verified the original 490 and final 568 entries.
  All four worker incarnations drained. The managed mount withdrew and its
  stopped acknowledgement was durable. The original broker then retained
  the archive flock at its execution-registration check. The nested cause is
  unknown. The original API, broker and first mount holder remain in custody.
  The normal retirement attempt issued zero stop requests. Keep that case
  preserved. `cnc003/held-nfs-control.json` has SHA-256
  `c8fac8052976fdde5383b2a6652e7decd7e9005daba9e7f437ac8184592d1a3f`.
  The protected closure evidence is indexed by
  `nfs/commission/installed20.956d8fb9c466/HELD-HANDOVER.md`.

- A separate empty-queue case qualified the disjoint test-2 original mount
  writable. Its paused issuer refused the native provider profile. The
  original holder withdrew normally. An independent two-UID census confirmed
  all 130 entries and 79,141 distinct regular-file bytes were unchanged.
  `nfs/commission/single-retire.uTnofQ8X/first-01.json` has SHA-256
  `7795f7fd4fa6c5dc07ab16f0935aed29fa7e618a3956d51f92728b73b551a518`.
  A fresh running-profile case `53cf733ce1aa` registered its selected API
  and broker, completed ordinary Validate `9b6f7601233442b28919221e8f437bf4`,
  and joined the original API, broker and holder. All eight original guards
  could be held during the final SQL check. The stopped acknowledgement has
  SHA-256 `bf3c4d3d74cceb12a1eac3e9ded1fe72bd419ac73661c245e8d429238cc4cf0f`.
  Both independent readers again matched the initial 130 paths, file bytes,
  permissions, inodes, hardlinks and ACLs/xattrs. The observer's private
  mount, namespace and device retired. The final physical packet has SHA-256
  `296c7590d3d2c21664220f300839524554b85cde84eb2010a075a5109577078f` in
  `nfs/commission/single-retire.uTnofQ8X/second-physical-01.json`. These
  job-free cases exercised fixture identity and normal withdrawal.

### Protected installed operator

Inspection of the previous wheel found no installed caller for the scoped
handover. The source control had exercised both transitions, but the native
operator could not request the same handback from its running issuer.
The optional native socket and protected approval and receipt directories
now bind both transitions to the original issuer. Dispatch remains drained
after either change. An orderly shutdown waits with the operator endpoint,
worker reports and original locks live until the handback has settled.
The operator, configuration, recovery and security guides describe the
installed commands and the meaning of pending and completed delivery.

Independent review reproduced the premature retirement of the operator
socket while its original scoped flock remained held, and a hidden mount
alias that the first path comparison accepted. Five independent controls
passed after both corrections in 29.15 seconds. See
`/var/tmp/c4.i2IkZE/hw.vtDh/REVIEW.md`. The final approval ledger passed
40 focused tests, and the native socket and installed/named operator
command passed 39. These totals overlap the integrated checks.

The packaged candidate tree was
`0934881474a6c7d802cb209a8eb7243fc4df8689`. Every one of its 389
packaged source blobs matched Git, and all 394 wheel RECORD entries were
verified. The wheel SHA-256 was
`af31b4e245b36f807241b3a4528ba75dd36fadf57143b9fa925a4a2fd6f3f353`.
An integrated focused run passed 188 checks in 66.85 seconds. A separate
UI run encountered an absent checkout-local `.scratch` directory before
the affected fixtures could start. Provisioning the same empty directory
used by the package gate allowed all 170 selected UI, operator,
configuration and documentation checks to pass in 33.16 seconds.
The commands, wheel verifier and JUnit evidence are under
`/var/tmp/c4.i2IkZE/hf.XC08/`. Registration and physical retirement on
the new installed disposable export case and the complete package gate
require their own evidence.

### Installed handover, controller loss and shutdown

On disposable test-2 case `f2618565040d`, the packaged operator changed
the original registered issuer from global/running to scoped/draining and
back to global/draining. Both transitions completed on separate root
approvals. The original archive flock and owner byte were observed during
scoped custody. All 117 SQLite tables were compared across the three cuts.
Only the selected mode, dispatch and the autonomous collector heartbeat
changed. Both readers matched 130 paths, 50 files and 79,141 bytes at
every cut and on the final read-only remount. This case had zero archive
jobs and establishes the installed ownership switch. The bundle is
`nfs/commission/single-handover.jhjm5_nr/receipts/handover-bundle.json`,
SHA-256 `dceb100ca84b1fc013cda53b773facc6b0d3542d4987cf9d0325746cb308f558`.

All three original processes exited, the mount withdrew and all eight
original guards were available. The stopped installation retained its
three original private socket entries. No listener remained in the
observed network namespaces. The host had requested broker stop 66 ms
before API stop. The inner installed exception was not captured. In two
separate selected local controls with zero claims, the real original
peer pidfd became readable in the broker-first case. The provider lane
entered HELD and successive drains failed after 5.073 and 5.004 seconds,
with all three sockets retained. With API-first shutdown, drain took
0.133 s and close took 0.037 s. All three sockets retired before the
peer exited. The paired receipts are in
`/var/local/c4.i2IkZE/h14d.CYPK/{broker-first,api-first}/evidence.json`.
The first installed socket evidence has been preserved.

In a separate selected process fixture, two consecutive controller deaths
retained both grant rows, both attempts, three jobs and all six worker
messages. The replacement refused stale callbacks, dispatch, recovery and
global handback. Both original workers and a descendant were positively
joined; the replacement still retained the original hold and epoch 2.
The independent SQLite comparison is `c3-crash-final-bylhb7so/verified.json`.
A confined kernel-only rehearsal then retained the original archive flock,
owner byte and scoped OFD ranges across the custodian's death. An
independent contender could acquire the second repository range only
after its own holder exited. The other range and target commit stayed
held until the surviving holder exited. The receipt is
`retained-ranges-x40g5f5a/result.json`, SHA-256
`45e5d230dd8932779eca20601de7d9275d8ad556394f2bfdf8e9502ee5140bf9`.
This tested the required kernel behavior in isolation. Actual physical
scoped effects still require separate qualification.

Run 14 selected 19,442 tests. Its configuration wire test found that
three modified source modules needed renewed semantic audit pins. The
generated browser contract and TypeScript checks changed only the source
digest and two UI context hashes. All 338 definitions, 167 routes and
20 operation results matched the prior contract.

An owned systemd unit also reproduced a refusal during the stop signal:
the same live pidfd, invocation and cgroup moved from active/running to
deactivating/stop-sigterm. The operator previously required the running
state even to observe a required handback. The revised operator can observe
that exact stopping controller and apply a global return. Both the operator
and the original issuer refuse a new scoped entry during shutdown. Worker
enrollment retains the ordinary running-state requirement. The manager
observation and original exit are recorded in
`handback-stop.RmODwR/manager-graded.json`, SHA-256
`9ebfa15bf4d685ead1d4f63f81347c2aa465d028abd0f9c794ca5654c868f56a`.
The operator, ledger, IPC, runtime and recovery enrollment suites passed
112 tests in 32.78 seconds. This manager replay used a disposable user
unit and tested the observed manager properties at the parser boundary.

The installed test-2 case `4bfc7f5402aa` used wheel
`dcd54b72bd489193a599ce640784b69811eaee81ed614220adf49127a58e035c`.
The root operator received a completed global return from the original
issuer during systemd stop. The durable receipt matched the reply. All
six original sockets retired. Eight original guards could be held after
the API, broker and holder exited. Two independent readers again agreed
on 130 paths, 50 files and 79,141 bytes. The final database comparison
covered 117 tables and zero jobs. Only the two autonomous collector
heartbeats differed beyond the expected control changes. The native
comparison in `nfs/commission/stopping-retire.P36HvsSa/native/stopping-grade.json`
has SHA-256 `17527bd19a8ccec980fbd987aa6ba74f738be4591a6c391b2787e32fdc848bbd`.
A separate selected process rehearsal claimed a previously queued job at
epoch 4 under the original global lock and returned busy to a contender.
All four attempts had matching stop and recovery records. See
`serial-return.r5DsVG/verified.json`.

### Durable exclusion during operator delivery

Review of the installed handover found two independent crash windows.
The receipt could reach disk before the SQL hold, or the successful global
mode change could clear that hold before the completion receipt was durable.
A fresh selected controller could then resume. The pre-repair component
reproduction is `nfs/commission/handover-durability.xAkXAaFs/evidence.json`,
SHA-256 `101feec62d0787644352f22409f15cff0cc123e48565a7cb0d03ec71533405ee`.

The revised, unreleased schema 20 reserves a digest of the exact delivery
in the draining transaction. The selected writer retains it across the
physical switch until it validates the original durable completion. All
19 released predecessor checksums remain identical. Prior schema-20
candidate images remain attributed to the wheels that created them.
The revised schema, upgrade and target-schema suites passed 38 tests in
512.60 seconds. Three separate checksum and exact-budget checks passed
in 26.36 seconds.

Four child processes were each killed during a protected global handback,
immediately before or after publication of the pending or completed receipt.
Each replacement initially refused dispatch. Three retained an outstanding
digest. A guarded restart could settle only the fourth case, where the
original completion was already durable. A second directory containing
byte-identical receipt files failed in all four cases. Five queued jobs
and zero attempts survived in each selected database. The synthetic provider,
actual selected controller, kernel locks and process deaths are documented
in `delivery-hold.bvvh0_qh/kill1-verified.json`, SHA-256
`267a0d8d51c2bb2eba88512af7d42d1e127e75254b716be58321a50d4f8ffbe0`.
The seven controller tests passed in 207.85 seconds and the five operator
and recovery enrollment modules passed 116 tests in 76.55 seconds.

The affected invariants are INV-025 for durable ownership and INV-026 for
frozen storage identity. AD-17 retains the original deployment lock.
Decision 184 records ordered scoped guards. Decisions 168, 174, 176 and
183 retain the single writer, fenced upgrade, provider and mount ownership
requirements. Updated human pages cover architecture, archive ownership,
Jobs, recovery, operations, database authority/operations, release
verification and native provider eligibility. No guide was created or
removed. The legacy public routes and consumer instructions retain their
existing behavior. Production rollout, publication, NAS changes and
cluster operation remain separate operator actions.

The full gate on tree `dca43b0a251f6221cd7bd2cb8feac9bd3d1560d6`
found a provider busy-drain test fixture that bypassed the authority runtime
constructor and omitted the new optional handover ledger and server. The
original provider operation was still running and its successor was queued.
A focused replay reproduced the missing-attribute exception in 5.42 seconds.
Initializing both optional fields as the real runtime does let the same
test reach its existing busy-drain refusal and verify the retained owner.
It passed in 3.61 seconds. The two JUnit records are in
`provider-drain.F7JffXKj/{repro1,fixed1}.xml`. This correction changes
only the test fixture.

## Completion evidence

The final `rtk proxy scripts/check.sh` passed 19464 tests with 52 deselected in 8971.27 seconds. All three locked package installation profiles passed on the same 2178 frozen inputs. The package gate result and full raw log have SHA-256 `643226a123384234c54637ae27a58a776a935fd8a8a256bc51b667854442845e` and `7c07cffc207cae7e200f0bea1b8280fe8ceb9123e2e15e0cd9863826f8438b1a`. Only the current and following task records and selector changed after the gate.

The final gated tree was `33226c9d80d3c239b8809fb5277d698799d69f54`.
It differs from the installed and fault-tested tree
`dca43b0a251f6221cd7bd2cb8feac9bd3d1560d6` in the corrected busy-drain
test fixture and this task record. Both trees contain identical product,
configuration, migration and build inputs.
Wheel SHA-256 `4ffb3fca783178a21da09ffe6463f4cbfaf419d920216cdf366ef284b0f2951a`
matched all 389 source members and all 394 RECORD entries. The protected
19→20 upgrade retained both the original target database inode and its
owner lock. Independent verification covered both complete archive images,
114 predecessor tables and 117 current tables. All earlier released
migration checksums matched. The selected prior release refused the newer
state. The revised release itself verified six selected backup bundles,
including two acknowledged simultaneous preparations, the drained current
image, and the subsequent held restore. Their receipt is
`delivery-hold.bvvh0_qh/verified-images-20.json`, SHA-256
`90dc7e77111eb0b02980a2cafd106285ab9467149b24b60979618e41182dc77d`.

In the fresh source rehearsal two unrelated preparations held independently
sealed claims and a third same-repository request received `repository_busy`.
A lost acknowledgement, a surviving worker descendant and stale-report
retries each preserved the original conflict. After positive stops and
handback, a previously queued job ran through its ordinary epoch-4 claim,
took the same archive flock, and excluded a fresh normal peer. Seven
nondelegated role units exited. The stored stop proof matched the recovery
record in all four attempts. The restore retained all four jobs, nine
original lock identities, two original running attempts and their six
acknowledged messages, while the high-water remained at four. A new
execution opened held. Both old callback sequences were rejected. The
independent handback and restore grades in `delivery-hold.bvvh0_qh/restore-control`
have SHA-256 `388dbda90f5924ff614f7c1cdca76811c46f66f5d1f67172e9f8091cf4a1e3af`
and `8ebbd13b2ecc9349c4d152675eb8d666a33eb6f1f1e8057cace6aecc3741168f`.
The source fixture supplied the storage and provider observations. All
SQLite, worker protocol, pidfd, cgroup, backup and archive-lock observations
came from the running case.

A separate process lost the actual SQLite acknowledgement after global mode
committed and before the original controller could relinquish custody. An
independent kernel observer saw the exclusive flock and both OFD ranges on
the same inode. Original and repeated requests returned pending, and five
queued jobs were retained. The replaced controller still refused dispatch
after the original's SIGKILL. See `delivery-hold.bvvh0_qh/lost-mode-ack.json`,
SHA-256 `a3fc69304c5524ccf60e50272250eaa3c6a98ee9155a8abed7acec53ee281852`.

The separate two-target transition control preserved 330 rows across 117
tables, 69 filesystem entries at each target and nine original locks. Its
grade and two negative controls are in `cnc003/fallback-regrade12.json`.
All 244 human pages and 44 helpers passed the documentation alignment check.
Affected operating, recovery, security, configuration, database, jobs,
architecture, ownership and deployment pages were updated. Existing
consumer, API and MCP entry points retain their prior contract. No human
page was added or retired. Exact focused, integration, backup, package and
schema verification commands are collected in `delivery-hold.bvvh0_qh/RUN.md`
and `nfs/commission/schema19-upgrade.z3n0ml1j/README.md` under the
private evidence root `/var/tmp/c4.i2IkZE`.

In the installed NFS case `8ecc29d3fb2d`, the stock host operator completed
both the scoped entry and global return. The latter was delivered to the
original issuer while systemd was stopping it. A read-only observer of
that same selected database recorded 764 samples on entry and 748 on
return. Both deliveries showed the old mode, the accepted SQL hold, the
new mode with the delivery still reserved, and release after completion.
The measured digest matched the original enrollment on each edge. There
were zero archive jobs. Across 117 tables the original collector's two
heartbeat advances were independently accounted for. The original API,
broker and holder exited, all six socket inodes retired, and all eight
original guards were held for the terminal SQL check. The two-UID NFS
inventory matched for all 130 paths, 50 files and 79,141 bytes. The
fixture mount and original case UID retired. See
`nfs/commission/delivery-stopping.g8pnby7_/RESULTS.md` and
`delivery-hold.bvvh0_qh/installed-final.json`, SHA-256
`5ca4eeac3ea545dbf117502a96576139989dcdc654b2e6241416e9111639a3e0`.

A separate serialized SDK control used four independently admitted branch
intents for one repository. Two immutable commits required 12 data GETs
and 655,514 bytes. The cumulative counts were 6, 6, 12 and 12 as the
selected generation changed through 1, 1, 2 and 1. Both same-SHA aliases
reused the original publication. The independent verifier joined each
payload to its worker, attempt, manifest and inode. See
`delivery-hold.bvvh0_qh/alias-verified.json`, SHA-256
`c0153af58f4fadad4f4711872e4a1f07436f77b00173af2ea1e083df6c3ec6bd`.

The supported physical command path remains globally serialized for this
package. The bounded scheduler, maintenance prerequisites, full physical
overlap and post-effect fallback are subsequent Stage 4 work. The parked
older test-1 broker retains its original lock and evidence. Production
enablement, deployment, publication, NAS changes and Stage 5 remain
separately authorized operator actions.

The preceding full run completed with 19,463 passed, one failed and 52
deselected in 9,300.87 seconds. The retained traceback identifies the
constructor-bypassing busy-drain fixture described above. Its complete log
is `16/check.log`, SHA-256
`e227ad1a56092c6071000aedca8652136f33d92eabaab8dd99edd2bf0848a737`.

The gate process finished under its original systemd invocation
`ac4926fea86c4015947f963fce393022`. Its interactive launcher had exited
while the original unit continued. A second observer pinned that live
unit and its pidfd, and captured the manager's exit status zero, retired
cgroup and raw gate result. The separate terminal record is
`join17.OXOw0x7N/terminal.json`, SHA-256
`b62903c6ea49aa3fe3c3c0389e3db923db5992f0225a61bbbe16bd47cabfdbc7`.
