# CNC-004: Add bounded concurrency and shared capacity reservations

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 4: Controlled concurrency](../2026-11-10-plan-controlled-concurrency.md) |
| Depends on | [CNC-003](cnc-003-scoped-ownership.md) |
| Owner | Stage 4 capacity and fair scheduling, one agent under the November 30 assignment |

## Outcome

Schedule unrelated work concurrently without overcommitting workers or storage.

## Required context

CNC-003; durable scheduler/jobs, target capacity-domain metadata, current sizing/free-space/copy-mode policies and progress accounting.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement durable fair selection across targets/repositories with configurable total job/file-transfer/hash budgets and conservative defaults.
2. Reserve remaining estimated capacity transactionally in a validated shared capacity domain; account for concurrent downloads, staging/copy publication and safety reserves.
3. Treat unknown target independence conservatively and expose an advanced operator binding only when automatic proof is unavailable. Never double-count free space across alias exports.
4. Recheck live capacity before allocation/publication and handle underestimated sizes/external consumption with safe pause/refusal, not partial publication.
5. Recover reservations on restart only after attempt/effect reconciliation; resize/release idempotently and retain ambiguous reservations until ownership is safe.
6. Record queue reasons and metrics without making high-frequency progress contend with admission excessively.

## Acceptance criteria

- Two unrelated jobs can execute concurrently within explicit aggregate budgets.
- Concurrent admissions cannot each spend the same free capacity, including shared-quota targets.
- Large jobs do not permanently starve eligible small/unrelated jobs under the documented fairness policy.
- Disk pressure and reservation uncertainty fail safely and keep reads responsive.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update concurrency/capacity configuration and operator tuning guidance with conservative examples and logical-versus-physical-byte caveats. Do not require users to configure scheduling internals for ordinary Sync.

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
| Unit | Fair selection, budgets, domain arithmetic, estimate error and reservation state transitions. | passed on working source | Schema 21 and migration suite, 17 tests in 313.80 s. The original phase/drain and broker-membership regressions passed in 28.26 s. |
| Integration | Real SQLite races, external pressure, restart and copy-mode obligations. | passed locally | The two-target pressure run passed 48 independent checks. The selected writer retained both debts after restart. |
| Functional | Bounded transfer and Verify overlap, queue reasons and near-full behavior. | passed locally | Two physical transfer/Verify runs and the selected same-target joint case passed. The installed NFS work has separate prerequisites. |
| Documentation | Contracts, links, examples and ordinary operator journey. | passed | Alignment covered 244 human documents and 45 helpers. All 79 ownership contract tests passed. The documented configuration, role units, drain and resume commands and commissioner flags were exercised. |
| Repository gate | Run `scripts/check.sh` under the current development contract. | passed | Gate 22 on the committed tree passed the offline suite, build and all three installation profiles. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated after the CNC-003 package gate. Preserve the original archive and target owners across delegated execution. Begin with the selected-writer admission transaction, durable fairness and capacity reservations. Qualify physical overlap in the owned fixture after the crash, conflict and maintenance prerequisites pass. The parked diagnostic broker retains its original custody.

On the working tree based on `2ee1833`, the protected dispatch, operator
protocol and configuration suite passed 126 tests in 22.55 seconds. A second
run of `test_archive_handover_runtime.py`, `test_archive_handover_records.py`,
`test_scoped_controller.py` and `test_job_controller.py` passed 130 tests in
184.49 seconds. The new `test_resume_uses_same_custodian_and_refuses_a_live_companion`
then passed in 37.37 seconds with a real selected SQLite owner, competing
companion process, original kernel locks and nonempty queue. Target recovery and
operator compatibility passed 60 tests in 19.01 seconds. The documentation
alignment check passed for 244 human documents and 44 helpers. These are
intermediate observations. The integrated physical fixture and package gate
remain outstanding.

The schema 21 capacity ledger, fair scheduling, three-hop release selection
and guarded migration tests passed 17 tests in 313.80 seconds. The original
20 migration checksums were unchanged. The private target-validation case and
ticket refusal test passed together in 24.98 seconds on real SQLite. They
cover a refused unqualified target, durable rotation after a declined ticket,
an insufficient-space refusal with zero attempts or allocations, and binding
a positive storage-capability result to the original boot, authority, physical
target and publication mode. The initial storage test omitted the original
target from its fixture inventory and correctly failed before that correction.

The crash, original flock/range, scoped grant and handover set passed 37 tests
in 81.65 seconds. The six-command mixed-maintenance case and ordinary live
producer-drain regression passed in 4.55 seconds. Prune, purge, recovery,
full Verify, repair and catalog refresh each returned HFMNT010 with two
repository grants active. The complete fixture file contents were unchanged.
The original inode still excluded an independent contender through handback;
the contender then acquired it and ordinary prune succeeded. Run with the
locked server and MCP environment:

```console
rtk proxy .venv/bin/python -B -m pytest -q tests/unit/test_archive_scope.py tests/unit/test_scoped_effect_pins.py tests/unit/test_scoped_job_schema.py tests/unit/test_archive_handover_runtime.py
rtk proxy .venv/bin/python -B -m pytest -q tests/unit/test_command_services.py::test_scoped_repository_holds_exclude_ordinary_maintenance_until_global_handback tests/unit/test_synchronize.py::test_runner_drain_joins_real_sync_producer_before_releasing_archive_lock
rtk proxy .venv/bin/python -B -m pytest -q tests/unit/test_job_effect_admission.py tests/unit/test_storage_provider_inventory.py::test_effect_admission_requires_current_private_capability_evidence
```

The protected native installation and the actual two-job overlap are separate
checks. The local confined SDK stream transferred and verified one cold member
of 137,221 bytes. Test exports 3 and 4 mounted with separate NFS file-system
identities and a common capacity domain. Their export roots denied the service
write permission. The commissioned write procedure targets a disposable
child on test-2. No production export was used.

In the first two-repository local run, both SDK workers wrote data during
the same 1.747704055 s interval (5,963,776 and 5,570,560 bytes).
Two offline Verify workers then shared 0.326731465 s, reading 6,160,384 and
6,094,848 bytes by domain counters. Independent kernel reads progressed
for both across 114 bracketed observations. Both workers verified 96 files
with zero findings. Four original pidfds were joined and the original
repository, owner and global locks were reacquired. A fresh replay measured
0.820482006 s of transfer and 0.307749777 s of Verify overlap. Each run
rejected 12 altered controls. The original plans, receipts, raw samples
and independent grader are in the owned `scoped-domain.ebTFHLkg/assay`
case under `/var/tmp/c4.i2IkZE`. These measurements cover the physical
data path on a local target. Protected NFS dispatch is being qualified
separately.

The private `physical-capacity21.HjeVKPuR/case-421f339f4df4` run used two
distinct mounted filesystem identities sharing one 4,194,304-byte quota.
With a 262,144-byte floor, requests for 3 MiB and 2 MiB each fit alone.
The selected writer refused both together. After the first writer synced
131,072 bytes, an external writer consumed 4,063,232 bytes and received
ENOSPC. Growth and the second admission were refused with prior debt
intact. After removal of the external file, a fresh 262,144-byte request
was admitted and its writer synced 65,536 bytes. Both remaining obligations
(3,014,656 and 196,608 bytes) survived closure and reopen. The independent
grader passed all 48 checks, including both real writer joins, rollback
and original namespace teardown. Observed evidence SHA-256:
`b42fbd1bb16c8e1feba325ae20067fcc9d6e82ba67f36ac1a788eedac43a2256`.

A second 4 MiB pressure run kept the ordinary Jobs and Library service
methods active across admission, exhaustion and relief. Four reader
threads overlapped in each phase. All 384 responses matched the original
queued job and all three selected Library entries, independently checked
against the closed SQLite database. Each percentile uses 64 observations.

| Shared quota | Jobs p95 | Library p95 |
| --- | ---: | ---: |
| First reservation held | 29.13 ms | 16.54 ms |
| Zero bytes free | 28.92 ms | 25.00 ms |
| External space released | 29.45 ms | 26.38 ms |

The case `c4-pressure-reads-eraXLt/case-0f6e52410661` retains the raw
intervals, all 48 physical and SQL checks and the independent read grade
`a402aa80fb7031fd18eefebaae198fdac2dc4a9b17e74f4526feef5c6367ac78`.
The later acceptance benchmark uses the Stage 1 corpus and transport mix.

The installed disposable test-2 case `5266f591ea77` completed native
Validate operation `83127d37110b40098d47e4849646431a` under the original
global lock on source tree `66ae52b3bcd9051de383a4a3eb464505b7f39494`.
The selected database and kernel observations matched target version 2,
NFS root inode 2, device 157, mount 1903, the current boot, provider policy
and a successful hardlink probe. Its three original role processes joined.
Two independent readers saw identical inventories before and after normal
unmount: 130 entries, 50 files and 79,141 distinct bytes. The raw and graded
receipts are in `cnc004-commission21.t6j0pl2v/effect-release`, with the
after-inventory grade `683522f091e1d0d51ae030cb463d6754f675a464abb69eba4d28abf245f5ef1e`.
The installed issuer hides the Root broker's proc directory. A separate
process test also showed that the inherited worker Landlock rule for
`/proc/self` names the supervisor even after a slot forks. Physical
dispatch needs positive checks for both original process boundaries.

The separate test-3 and test-4 mounts used NFSv4.2 over TCP. They had
distinct filesystem IDs `c24391970064d81e` and `d5b427e5003c0c67`, each
with root inode 34. Both complete root listings were empty. Both mount
profiles permitted writes, but the login and managed initializer identities
had only read/search access to the root-owned mode-0755 directories.
All four probe processes joined. Six concurrent samples on each mount
observed their common 7,821,512,933,376-byte capacity. See
`new-exports.dtEmJmxr/verified.json` and `export-capacity.WB4ByUJ0/run-static1`.

Two scheduler regressions exercised live registered planner processes.
With a one-workflow budget, a drain followed by immediate resume used to
issue a second ticket while the first planner was still running.
With a one-row candidate page, five consecutive polls returned busy while
a different repository still had room. The two tests passed together in
50.76 s after the controller retained the original planning seat through
drain and excluded already-ticketed jobs before paging. Six related
capacity, restart, bypass and original-join tests passed in 52.29 s.
The initial failures and corrected runs are in `c4-planner-qa.yilddu_n`.

```console
rtk proxy .venv/bin/python -B -m pytest -q tests/unit/test_job_effect_admission.py::test_original_planner_retains_its_seat_through_drain_and_handback tests/unit/test_job_effect_admission.py::test_live_planner_excluded_before_fair_candidate_page
```

On frozen integration tree `2c5bf8af959a0ec8693ea3fe151b95f382101b3f`,
181 tests passed and one migration assertion failed in 1,918.08 s.
The populated schema-16 fixture had rolled back the injected failure,
retained both historical rows, retried and published schema 21. The
test still expected the schema-20 catalog. Its corrected assertion checks
the new table and trigger definitions and SQLite's four new implicit
indexes. The migration, planner and stopped-session regression set then
passed all 37 tests in 73.08 s (`c4-scheduler-review.qhMndo/checks.log`).
An overlapping check of the native cohort, scoped grants, worker
callbacks and process identities passed all 103 tests in 377.42 s
(`h.dGm4We/checks.log`). The eleven-module frozen run and its original
failure remain in `c4-combined-lutsAN`.

A fresh populated schema 20 authority ran the protected upgrade using the
actual wheel from `2ee1833` and the schema 21 candidate wheel from tree
`eee0823b51933524765c86c22dbfe0113c7ad824`. Freeze retained the
predecessor image. Prepare applied the migration while the external selector
still named the frozen predecessor. Publish selected schema 21. All 116
existing non-migration tables, the twenty original migration checksums, the
queued Sync, the native database inode and nine original lock identities
survived. The new ledger contained ten empty tables and a single zero
capacity clock. The schema 20 wheel verified its backup then returned
`HFAPI023` on the schema 21 selector before opening SQLite, a socket
listener or the archive. An independent reread found the entire selected
state identical after refusal. Each of the following steps exited zero in
the owned `c4-release21.15foHewh` case.

```console
rtk proxy .venv/bin/python -IB drill.py seed
rtk proxy .venv/bin/python -IB drill.py freeze
rtk proxy .venv/bin/python -IB drill.py prepare
rtk proxy .venv/bin/python -IB drill.py publish
rtk proxy .venv/bin/python -IB drill.py old
rtk proxy .venv/bin/python -IB drill.py verify
```

The complete backup verifier saw 117 predecessor and 128 successor tables.
The comparison report has SHA-256
`110439160d1d6721d21fcf321ba9da7029e5dddc5c8af51af388d7d51195ee7e`.
The prior-reader refusal report has SHA-256
`09e944f07875544b75861837839cd7a5e6d681f8186a51e2ae16f70e59dfbc0e`.
The rehearsal used the release wheels and a local, process-owned maintenance
fence. The installed NFS qualification uses its own protected issuer and locks.

The SDK planner now stops at the first member beyond the agreed limit,
including directories. Previously it drained all 12,345 rows in the
oversized fixture before checking the 4,096-member bound. It rechecks the
same planning ticket between bounded batches and closes the listing on
refusal. Ninety planning, protocol and worker tests passed in 18.81 s.
Four refusal cases exercised failure to acquire the original companion or
trust, loss of a decline before send and loss of its acknowledgement after
acceptance. The test passed in 18.94 s after reproducing the original
stuck seat. A stopped planner with an undelivered decline released its seat
only after the controller observed its original pidfd exit. The selected
SQLite fairness regression retained a feasible older request's priority
through three transient poll shapes after four same-domain admissions.

The installed test-2 case `f4f48fb1d102` reached a positive native
Validate acknowledgement (`f5860671f0ab4128bee0cf3a6b186d9b`), switched
to scoped dispatch and enrolled the original writer, verifier and helpers.
The selected API accepted guarded Sync `2f7ba5390aa747a9b55d57b75a4dbcdc`.
Replaying its original key returned the same job. One fair visit was observed,
with zero capacity allocations, attempts or transferred bytes at this cut.

A separate real Unix socket and selected SQLite writer reproduced a
failure on the first ticket refresh. The issuer compared the original
offer to a request containing the additional expected ticket ID and
closed the connection. After correcting that comparison, an independent
worker session received its original ticket on refresh and the server
refused a handler reply naming another ticket. The regression first
failed in 39.29 s and then passed in 54.30 s. Both process histories
and traces remain in `c4-ticket-wire.LEiTld` and
`c4-ticket-positive.06r8zZ`. Run with the locked server and MCP environment:

```console
rtk proxy .venv/bin/python -B -m pytest -q tests/unit/test_job_effect_admission.py::test_planner_refresh_crosses_the_original_worker_socket
```

The superseded gate on `a38b15316f1d1ab2cf25ba67e90c13bc9897b197`
completed lock/sync, formatting, lint, types and documentation. Pytest
reported 2,140 passed and 52 deselected in 1,422.42 s on ordinary
interrupt. The original runner recorded its own exit and source manifest
in `18/result.json`. Log SHA-256:
`990b79e18d02493ac0659b3f63a31c22abc7d1e136b02c2d0d67fad40a8b558c`.
The corrected source went to a fresh package gate. Installed NFS qualification has its own original fixture evidence.

On frozen tree `6f110369bb860148e9ba4df8df1fba0f13d60193`, one selected schema-21
controller granted a cold Sync and an exact-publication Verify for different
repositories on the same local XFS target. Their configured and observed
peaks were two workflows, one transfer and two hashes. The two original
attempts occupied epochs 1 and 2. A third registered verifier requested the
writer's repository, received `repository_busy` and acquired no attempt.

The writer fetched all 96 frozen members over loopback HTTPS and hashed its
6,291,456-byte transaction spool. The verifier independently read 6,291,456
bytes from its original 96-file publication. The common interval lasted
9.622096175 seconds. The original writable file descriptor and the verifier
process's read counter each advanced 5,898,240 bytes during that interval.
The selected SQL writer acknowledged the full totals for transfer, spool hash
and Verify. The two replay programs checked the original grants, physical
inodes, capacity charges, issuer and producer identities and three durable leaf
joins. Ten substitutions of identity, content, timing, progress or stop evidence
were refused in the physical replay. Three additional substitutions of the
archive guard, enrollment or planning ticket were refused in the issuer replay.

The case used a local provider observation and same-UID user services.
The original private socket, kernel locks, sealed grants, SQLite authority,
phase helpers, HTTPS reads, spool writes and offline Verify were exercised.
The source fixture retained both uncertain attempts and their reservations
after all three role units exited. Its publisher and installed NFS commissioning
are assessed separately. The first three case attempts retained their diagnostics
for the observer's disallowed SQL pragma, incorrect caller checkpoint and an
unavailable proc accounting read after producer exit. Replay from the external
case directories under `/var/tmp/c4.i2IkZE`:

```sh
rtk proxy env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/var/local/c4.i2IkZE/19/src:/var/local/c4.i2IkZE/19:.:/var/tmp/c4.i2IkZE/c4-selected-payload.2TH8thGA /var/local/c4.i2IkZE/13/.venv/bin/python -B replay.py r061efda
```

In `j4.GhxET16f` the replay receipt is
`a435e2d93dcb52df14c6685d16b72e85f34209c6d240e200b32442919fb49232`.
In `c4-selected-payload.2TH8thGA` the independent physical replay and its
controls are in `replay-1.log`, SHA-256
`7c23df732c53e01e46104cef8696f3e52a10afd5def00e662791ecbef0600f1d`.

The installed test-2 case subsequently canceled its original queued Sync.
The protected handback returned to globally serialized execution and left
dispatch drained. All seven original worker/helper pidfds signaled, both
worker cgroups disappeared and the original API, broker and witness retired.
The source mount holder kept its original FLOCK and mount 1903. Its teardown
refused a case-local ancestor mode change from 0755 to 0700 before planning
an unmount. Six original fixture events survive. The required planned-unmount
and original dispatch evidence for independent successor recovery are absent.
The original holder and records remain available. See
`cnc004-physical21.sqraxpef/effect-release/held-original-observed.json`,
SHA-256 `69a927560f6e689783fcd537a3e7174c1fcba2f4620e24f3cab0ab0f714185ca`.

The corrected candidate physically qualified the read-only test-2 sibling.
Its distinct sentinel and inode share the held archive's full filesystem ID.
It refused a separate writable placement with HFMNT017. The test-2 parent
also overlaps the still-mounted child. On test-3 and test-4, 360 paired
observations over 184.38 seconds recorded the same 7,821,403,881,472 bytes
available on their shared NAS capacity domain. The original reader and both
mounts retired. The nonroot write-access checks on test-3 and test-4 returned false.
Those observers never attempted directory creation. The stock creator's
descriptor-relative exclusive mkdir determines whether it can provision a
fresh fixture child. The new holder's protected local parent and withdrawal have
a separate kernel-credential rehearsal. Installed effectful NFS acceptance
remains open. See `cnc004-single21.WaOhQq82/PHYSICAL-READINESS.md`.

A second local case ran the unmodified stock Verify worker from idle polling
through its preparation acknowledgement. Its credential-free child read two
files and 131,072 bytes, reported zero findings and joined. The independent
executor and both original role units exited. The selected writer durably
acknowledged receipt
`930fe09481e7525fc122cc37391357c888a23a989f460e3063c4ba0da2e8813c`.
After the peer stopped, the uncertain attempt retained its allocation. Cold
replay reconstructed the plan, physical files, grant, leaf join, canonical
receipt and progress counter. Run from `w4.FUdzHr6A`:

```sh
rtk proxy env PYTHONPATH=/var/local/c4.i2IkZE/19/src:/var/local/c4.i2IkZE/19:. /var/local/c4.i2IkZE/13/.venv/bin/python -B grade.py rfc5b775
```

Its two independent outputs have SHA-256
`05a86f091d5d7a99d5779295cf606d0cfa26cfe55c2492b5a49055897da3249e`.
The preceding setup cases retained the refusals for an incorrectly permissioned
private socket parent and for a verifier which had yet to register.

An independent cold Sync ran the same unmodified worker entry with the
original enrolled writer and a private HTTPS origin. Two member HEAD/GET pairs
produced 131,072 transfer bytes and the same hash-byte progress. Its two
original leaves joined. The original transaction's on-target receipt and
the selected SQL receipt matched byte for byte
(`ed6d4ddae6d97951dc8b200eb877c05cedacb908d597902df4a103cb8c8f341d`).
The journal stayed at the staging checkpoint. The uncertain allocation retained
1,572,864 bytes after the role units stopped. Two cold replays matched the
journal, spool inode and contents, per-file hashes, TLS observations and both
joined leaf digests. From `sw4.GWxyHVEC`, run:

```sh
rtk proxy env PYTHONPATH=/var/local/c4.i2IkZE/19/src:/var/local/c4.i2IkZE/19:. /var/local/c4.i2IkZE/13/.venv/bin/python -B grade_sync.py rbcc8a05
```

The replay output SHA-256 is
`308f9bf4934f5d58b009fd33d6f4cef79472763c2f7d7788c9d51957c04cb3d5`.

A separate schema-21 replay checked five scheduler cases on independent copies.
Rotation reached all 101 jobs across a 100-job page. Four actual same-pool
bypasses caused the fifth to wait while independent work remained eligible.
Unknown domains in either direction shared the budget. Restart preserved
uncertain obligations, and repeated resize/release operations had the same
result. Ten malformed or uncommissioned profiles were refused. Reproduce on
the frozen source from `c4-accept-replay.sW6PTqOB`:

```sh
rtk proxy env PYTHONPATH=/var/local/c4.i2IkZE/19/src:/var/local/c4.i2IkZE/19 /var/local/c4.i2IkZE/13/.venv/bin/python -B audit.py
```

The observed result is `verified.json`, SHA-256
`0c78abf855aee076c9447f113bef03a1e579b597a05a454e25450ead77f21c6d`.

The retained-issuer Verify rehearsal in `rr4.UMFNU4fA/r753a41b` exercised
the stock recovery route. The controller, pinned unit and observer refused
recovery while the original worker and its registered child were alive.
Recovery still refused after the child joined while its worker remained live.
Once the original processes and cgroups had retired, a fresh independently
pinned observer re-read the original publication. The selected issuer recorded
a stopped, retry-ready attempt and a needs-attention job. Only after the
observer joined did the reservation retire. The protected transition returned
the original archive FLOCK (device 64768, inode 300272824) to global mode,
both listeners drained, and the owner exited 0. The physical hash, SQL receipt,
131,072-byte progress record and original consumer files remained intact.
The earlier cases retained their clean-FD and protected-handback refusals.
From `rr4.UMFNU4fA`, replay the closed local XFS case with:

```sh
rtk proxy env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/var/local/c4.i2IkZE/19/src:/var/local/c4.i2IkZE/19:. /var/local/c4.i2IkZE/13/.venv/bin/python -B check_prepared.py r753a41b
```

The replay SHA-256 is
`3b75f12ae22d529e4eadbefa76a99eb395165703f6350cab4f9d668b70f73066`.
The installed enrollment and final stage-wide fallback remain separate checks.

The candidate wheel from source tree `6f110369bb860148e9ba4df8df1fba0f13d60193`
also passed the six-phase successor drill in `c4-release21-final.kHhMFq2Q`.
The predecessor seeded a nonempty selected database with a queued Sync.
The candidate froze, prepared and published schema 21 locally, preserving
the nine original lock inodes, the database inode, the queued job, the
contents of all 116 application tables, and all 20 predecessor migration
checksums. The predecessor refused the new selection with HFAPI023 before
opening SQL, binding its socket or accessing an archive. The two backups
passed verification. The candidate wheel SHA-256 was
`6d13fa9767b99e42a4501c56ef9fff1a07872e03774fda76c729ec0af086395a`.
The graded output SHA-256 was
`69ed38823c239de722b095dded80f4032c379a56ddb90c5fe4b4c939fa038f00`.
The recorded interpreter ran `drill.py` under `-IB` separately with `seed`,
`freeze`, `prepare`, `publish`, `old` and `verify`.

The unmodified site fixture wheel refused the new test-3/test-4 pair before
any NFS operation. The original approved pair passed. The independent replay
in `export-create21.TTq4wcDx/gate.json` has SHA-256
`ad2e634d4fca083bcfa4e9d7cb36b9861c9d094b06ce6e2c83d008e770fa04d7`.
The separate test-export commissioning change binds the complete new pair to
the shared capacity policy and requires a freshly qualified program and payload.

## Human documentation review

| Human documents | Disposition |
| --- | --- |
| Configuration, Jobs and Operations | Updated the default limits, example configuration, waiting reasons, drain and resumption. |
| Archive execution ownership, Security, INV-025, INV-026 and decision 184 | Updated the boundaries between serialized and scoped preparation, the owner of each phase, and the evidence required to withdraw or recover ownership. |
| Database authority, database operations, schemas and Recovery | Updated admission, fairness, capacity accounting, schema 21, predecessor compatibility and treatment of ambiguous reservations. |
| Containers, CentOS deployment, native provider programs, storage provider and scripts | Updated protected upgrade, native commissioning, role inputs and rollback procedures. |
| Architecture, CLI, API, MCP and Consumers | Retained publication checkpoints, command and transport behavior, and the existing consumer-copy and grace rules. The new scheduler prepares private bytes. |

The corrected ownership guide passed `rtk proxy .venv/bin/python -B scripts/check-docs.py`
and `rtk proxy .venv/bin/python -B -m pytest -p no:cacheprovider -q tests/unit/test_archive_ownership_contract.py`
(79 passed in 1.12 s). The external example check loaded the documented two-job,
two-transfer, two-hash configuration and verified that all three defaults are one.
It rendered the writer and verifier units with the documented single slot, matched
the drain and resume flags to their stock help and checked all 17 commissioner
options. The replay and output are in `c4-package-review.xeU11F/latest-guide`.

## Requested pause on 2026-11-29 (writer local time)

The source, tests and evidence are staged in the isolated `c4-integrate`
checkout. The ordinary gate on tree `6f110369bb860148e9ba4df8df1fba0f13d60193`
passed the lock, format, lint, type and document checks. Its pytest session
was interrupted at the operator's request at 41%, in `test_job_schema.py`.
The interrupted pytest temporary-directory finalizer raised `KeyError`.
The original manager exited 1, the original cgroup retired, and the frozen
source manifest reverified. Rerun the full gate on resumption. CNC-005
has not been activated. The external handoff is `stage4-pause.2houirrB`.

The separately authorized test-3/test-4 commissioning fixture ran the
protected program from tree `4c004b8ae9f946d7c293e65bb78599ab412e6ad2`.
The fixture suite had passed 1,318 tests locally. On the NAS, each original
nonroot creator (UID/GID 1000:1000) attempted exactly one descriptor-relative
`mkdirat` at its respective mounted export root. Both kernel calls returned
`EACCES`. Neither created a child or reached archive initialization. Both
new mounts were withdrawn normally. All seven observed actors and six
original process groups retired, and an independent observer reacquired the
original fixture lock. The previously held test-2 evidence remained in
custody. The closed case is `export-create21.TTq4wcDx/kit01/independent-closure.json`,
SHA-256 `605d699c276ac8d3977a515d8a06ba1856288fa54b6bc7fe21d6fb47e620d25d`.
The operator authorized child creation permission for the fixture identity.
The observed export permissions still require that grant for a writable
fixture. No NAS permission or production setting was changed.

## November 30 resumption

The original CNC-004 index reproduced the pause patch byte for byte and
wrote tree `b41c5ad60c3eef453ee7aed01ee8aae15bec93ad`. Its only changes
from the prior gate snapshot were the ownership guide and this task record.
The scheduler, capacity, joint transfer/Verify, original-issuer recovery and
schema 21 drill evidence above therefore applies to the resumed code. The
capacity, effect-admission and ownership contract modules passed together
(98 tests in 172.98 seconds).

The restored local gate checked the original offline Python cache, frozen
pnpm store, Chromium and the pinned Caddy. Its login-user service cleared its
inheritable, permitted, effective and ambient capabilities before running the suite. A private copy of certutil
from the signature-verified matching CentOS NSS package passed a disposable
database check. Default and strict placement preflights passed. The launch
and input receipts are in `stage4-resume.7qQ7d1B8`.

The full gate on the resumed index found stale browser contract pins after
private changes in `server_config.py` and `verification.py`. Review and
regeneration preserved the public wire definitions. The source bundle digest
and the reviewed UI bootstrap context changed. The Python configuration and
indexed-body encoding modules passed all 34 tests on the corrected source.
The job wire module passed all 59 tests. The browser generator checked 338
definitions and the browser unit suite passed 4,967 tests. A separate HTTP
pressure run passed. Its failed gate run retained the original `HFAPI005`
CAS confirmation at expected Library version 14.

The supervisor confinement test exposed a further placement requirement.
The kernel-backed check passed with an XFS virtual environment and refused
the same program with an environment under `/dev/shm`. Its mount ancestry
crosses `devtmpfs`, which the product refuses for protected control inputs.
The replacement launcher places development dependencies on a verified
private XFS directory. It adds the dependency allowance to disk admission and
keeps the frozen cache, input and post-run source checks. Under both default
and strict placements, the supervisor read its three control inputs and was
denied access to unrelated state and target data. The measured dependency
allocations were 152,436,736 and 357,281,792 bytes respectively. The receipt
in `stage4-resume.7qQ7d1B8/xfs-qualification.json` has SHA-256
`7fa3f367ddcf4084651e65a12aa1420f618183b71c51ea0d015e7e0aa075701a`.

The November 30 default gate completed pytest on the original staged tree.
It reported 19,517 passed, 31 failed, 27 setup errors and 52 deselected in
9,543.83 seconds. The setup errors and 28 failures used the stale wire
pins. The other three were the HTTP pressure sample, confinement placement
and the cohort help entry point. The manager exited 1 and its cgroup retired.
The source manifest reverified. The SHA-256 of the complete gate log at
`/var/tmp/c4.i2IkZE/20/check.log` is
`601f62c54d5b19a501596b0e39631bbb60780df0fcc256318c6dd0a99fd26b4b`.

The cohort launcher now reads the command-line arguments in its ordinary
`main()` entry point. The documented help call passed the inspection test
that forbids access to credentials, processes and network resources. Explicit
service arguments still reach the same fixed-profile validator. The script
help, physical cohort and supervisor pin modules passed 95 tests in 15.19
seconds.

The exact 58 failed or errored test cases from the first full run then
passed on the reconciled source in 143.10 seconds. The replay used
`pytest -p no:cacheprovider -q` with the original node IDs recorded in
`stage4-resume.7qQ7d1B8/gate20-failed-nodes.json`. The log SHA-256 is
`e678773d01e815d10db0b21d59cf67e6df666e52fedb4000b9ae9a1a72261ace`.

The protected test-export case `8f8845f63832` rechecked the effective grant.
The two actual `mkdirat` calls as UID/GID 1000:1000 each returned `EACCES`.
Both new mounts withdrew normally, all seven actors and six helper groups
retired, and the original fixture lock was independently reacquired. The grade
in `stage4-resume.7qQ7d1B8/commission/kit01/grade.json` has SHA-256
`83c953eff0d070e69f2ef6fd32d3d60ad67e4a1df481829232f19ae69fb76f1c`.
Installed validation requires the approved child-creation permission on both
exports. The original test-2 holder still owns mount 1903 and its lock. Its
journal ends at event 6. The planned unmount, original drain and unmount
launch receipts required by the recovery procedure are absent. The original
holder remains in custody. The second observation is
`stage4-resume.7qQ7d1B8/original-held-after.json`.

## Completion evidence

Local commit `05670754c3c7cdf0b5a73c03d0da1ec21297bde0` contains
tree `4716c8b1a07a52527de1a7c58b142fc42522328a`. Gate 22 ran the complete
`scripts/check.sh`. It passed 19,575 tests with 52 deselected in 9,497.26 seconds,
built the sdist and wheel, and passed the base, server and server-plus-MCP
installation, import, help and version checks. The detached manifest reverified
and the original unit retired. The log is `/var/tmp/c4.i2IkZE/22/check.log`,
SHA-256 `0694f375c7e4df65226e8dd66dcfb4232da785117e938df901212d7ec650d0da`.
The four earlier planning edits on main matched the saved patch after delivery.

Gate 21 on the same tree had 19,574 passes and one fixture setup error. Its
stale-health SQLite read returned `HFAPI005`. All 36 module tests passed in a
focused run. A separate replay of that read returned all 256 uncached samples
under the normal 1,000 ms deadline, with p95 1.37 ms and a maximum of 2.57 ms.
The complete gate then passed with the same source and limits. The installed
NFS scenario proceeds under CNC-005. CNC-008 owns the strict integrated gate.
