# STG-004: Route jobs through exact target contexts

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [STG-003](stg-003-host-storage-provider.md) |
| Owner | Stage 3 implementation |

## Outcome

Execute existing archive algorithms against the intended target without global-path leakage.

## Required context

STG-002/003; worker protocol, command services, archive layout/preflight, publication/verification/recovery code; capacity policy and current global lock.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Resolve a validated target snapshot into an immutable execution context; remove hidden singleton-root access from execution paths without allowing caller-chosen raw paths.
2. Recheck provider/mount/sentinel/spec and relevant policy before each mutating attempt, regardless of cached Ready status.
3. Route cache, staging, publication, reports and recovery evidence consistently within the chosen target's layout. Keep same-filesystem invariants and explicit copy accounting.
4. Preserve the existing global mutation exclusion across all targets in this stage; do not smuggle concurrency changes into path refactoring.
5. Carry target identity through exact publication results, job recovery, verification confidence and retained evidence. Reused SHAs on another target cannot inherit physical verification.
6. Drain or refuse disable/unmount operations while relevant workers still own target resources.

## Acceptance criteria

- Jobs for two targets affect only their admitted target roots and evidence scopes.
- Wrong/missing remounted storage is caught at execution even after an earlier successful health observation.
- Global serialization and old consumer publication guarantees remain unchanged.
- Target-local recovery cannot accidentally inspect/repair a same-named repository on another target.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update worker/architecture/recovery and operations references with target scope. Explain destination-specific job failures and drain requirements without requiring users to learn internal layout classes.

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
| Unit | Test target context/path construction, authority revalidation and target-qualified result/verification identity. | Passed focused suites | `tests/unit/test_job_protocol.py`, `test_job_worker.py`, `test_target_job_schema.py`, `test_target_jobs_api.py` cover frozen intent and protocol scope, wrong publication, and missing target. |
| Integration | Run sync/verify/prune/repair fixtures against two isolated roots with identical repository/SHA names and inject mount-binding changes. | Passed on local roots | Real SQLite and subprocess Plan/Sync/Verify, guarded prune/repair, stopped-worker recovery and ordinary-file publications. The offline observer inspected the admitted publication under the original controller's kernel flock. A two-target backup/restore held both queued jobs until the retained Verify manifest was restored. Kernel NFS identity and enrollment came from fixtures. |
| Functional | Submit jobs to each target through the real API and inspect actual files/manifests/results, including target disable during queued work. | HTTP/SQLite and installed two-target publication passed | A queued job retained its scope after drain. The installed API admitted four successful Syncs and four exact Verifies on two resident NFS archives. A separate consumer copied each publication through a read-only view. A linked retry used the parent's resolved revision and target. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | Alignment and native role examples passed | `rtk proxy .venv/bin/python scripts/check-docs.py` checked 242 human documents and 44 helpers. The v3 Sync example parsed against its authoritative model, and `systemd-analyze verify` accepted all three rendered roles. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | Passed all 28 steps on `a7122b92` | On November 24, `rtk proxy scripts/check.sh --require-web --with-build` reached the default pytest suite on tree `20cd6821` before the installed journal refusal. A subsequent run on `5981e34c` passed its first seven steps and reached 20% of pytest before the stock installer repair and native unit delivery superseded that tree. The complete assembly `ad8ac527` (tree `e980761c`) finished default pytest with 19,144 passed, six failed and 52 deselected. All 2,123 tracked inputs matched at termination. The six failures and their repairs are recorded below. On corrected tree `6c70da3e` all 19,150 default and 16 installed-wheel tests passed, as did every required web/build step. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

Activated after installed provider qualification at `a8c6208d`. Implement the
negotiated job format, its atomic SQL admission, and the native worker's
target-bound execution and recovery under the existing global lock. Preserve
legacy job and publication identities. Schema 19 retains earlier migration
checksums. ADR-183 and INV-026 describe the target scope. Human reference
changes cover the v3 REST resources, schema and configuration negotiation,
dedicated native workers, verified publication selection and restore holds.

The first installed schema19 Validate reached its original checkpoint and
committed its SQL execution context. The broker's journal then refused the
selection as `journal-unsafe`. The original custodian withdrew its fixture
through the constrained provider. The unresolved operation, SQLite files and
checkpoint remain preserved. The journal now uses the same supported selection
schemas as the native bootstrap and retains earlier journal records. The
repaired wheel accepted the original captured epoch. The 220 focused journal,
bootstrap, native runtime and context tests include schema19 paired publication
and replay as well as refusal of unsupported epochs before publication.

On the same writer, the repaired installed broker validated the original test
archive and realized the managed test archive. SQLite recorded both successful
observations and the executor acknowledged both stops. Both NFS mounts were
resident when the writer and verifier registered. The first v3 model Sync
failed before Hub access or publication with `HFMNT016`. The worker's systemd
unit recursively bound each mount parent, giving each NFS leaf two entries in
its private mount table. Removing those two parent exceptions in a confined
diagnostic unit presented one leaf per target, each with the approved source
and `rw,nosuid,nodev,noexec`. The original registered fragments are pinned.
The [worker guide](../../../jobs.md#native-target-job-workers) documents cold
qualification with the narrower units.

The original managed withdrawal for that registration remained unresolved.
After its actors had stopped and released their locks, an ordinary host
unmount removed its managed fixture. The custodian released the original
fixture. SQLite retained the running operation and its original journal.

On the next registration both targets became Ready. A Sync timed out at
the archive lock after the provider recorded its stopped acknowledgment.
The controller now waits for the broker to confirm release before it claims
work. A pre-commit check rolls back a raced claim and its attempt events.
The focused controller, serial provider, REST and stopped-worker suites
passed 80 cases. A separate Sync resolved the model on the real NFS target
and saved a failed transaction and run report. The disposable worker's
setgid restriction prevented publication staging. The worker guide now
specifies the writer and offline verifier modes required by the consumer
contract. This registration's own broker then drained and unmounted the
managed target, recorded success in SQLite and acknowledged its stop.
The original custodian withdrew the second mount. Both mountpoints were
clear and all seven original locks were available.

The installed 0.3.13 wheel with SHA-256
`4b5e89fd8c761eb040dc67ded5ce36ad7315394951377fb1ce4892cc731f3c6f`
ran on the writer with the model and dataset assigned to each target in
turn. The original and managed archives shared a capacity domain. A first
Sync remained queued until the provider released the global flock. The
local Hub then returned HTTP 503 for the resolved model payload. After the
original job failed, its v3 Retry published the same immutable model
revision on the original target. SQLite retained the failed attempts and
their original run reports.

Physical readback found different publication IDs on the two archives for
each identical repository and revision. The normal offline verifier checked
all four publications. The unmodified consumer example copied the four
payloads under a separate UID through read-only views on the writer. Each
copy matched its own manifest. The retained evidence includes the current
and retained revision refs, manifests, copied bytes, and target-local reports.
After the workers stopped, the same registered provider drained and removed
its managed mount. The original custodian withdrew its mount. Both test
exports were absent in all 37 observed mount namespaces and all seven
original locks were available.

A separate installed worker began a managed Plan with both test exports
mounted. The API accepted cancellation while the worker waited for the
selected repository. Its original process exited and its cgroup disappeared.
The enrolled read-only observer then reconciled that attempt under the
original controller's archive lock and exited successfully. The API returned
`cancelled`, one stopped attempt and `original_availability=not_produced`.
The selected Library entry remained in the intent. At this point the Plan
had produced zero item rows, transactions, reports or publications. The
first evidence reader expected one item and stopped after the observer exited.
Reading the original job and outcome established the actual cardinality
without replaying the Plan or authorizing another observer.
Both physical inventories still matched the original four publications.
The same provider drained and unmounted the managed target under operation
`92667e2a1bb9416d84171a7e457d9823`, and SQLite recorded its successful
outcome and stopped acknowledgment.
The original custodian then withdrew the other mount. Neither case source
remained in the 35 visible mount namespaces. All seven original guards
were available, the temporary socket labels were restored and SELinux
remained enforcing. An independent read of a copy of the stopped database
and WAL found the original cancellation recovery record, one stopped
attempt, zero materialized items and zero original results.

The stock 0.3.12 release verifier originally required both the schema18
cutover marker and the latest schema. A disposable stock authority went
through the normal backed-up freeze, prepare and publish commands on the
same host. The repaired installer accepted its schema19 successor and
verified the original cutover, upgrade preimage, final backup and original
locks. A subsequent release rotation preserved ordinary model and dataset
Library changes. The stale backup and wrong preimage cases refused. All
52 installer and selected-release tests passed. The production writer
continued serving 0.3.12 during these checks.

The assembled wheel (`77e66ab0`) matched all 695 saved original reader
responses from 0.3.12, covering 165 models, 265 publications and 11,964
manifest entries. The saved inventory contained zero datasets. The owned
NFS workload above exercised dataset publication and verification on both
targets. The assembled wheel differs from the NFS job wheel only in the
stock release verifier and its wheel record.

The assembled gate on `e980761c` found a failure while preparing the
historical schema-8 migration fixture. It called the current claim helper
without the sealed job intent, before inserting its simulated old attempt.
The fixture now passes the original admitted intent as the controller does
for a fresh claim. In a real database the schema-9 migration retained the
old token digest, attempt seal and selected ordinal. Both migration cases
passed and the original foreign-key check was clean.

The same run exercised the optional MCP profile with the new v3 REST
routes. With MCP enabled and disabled, a reader's Sync request correctly
returned HTTP 403 before the body was read. The separate REST/MCP parity
test still expected HTTP 422 for v3 writer-only routes. It now uses the
existing writer-only route inventory. The two acceptance and REST modules
passed all 56 cases. Five additional cases checked actual Unix and TCP
listeners and all fourteen indexed tools with archive access denied.

The read-page browser fixture contained 1,141 distinct serialized Python
examples after v3 job support. Its 1,024-example ceiling prevented the
page from exercising its decoder. With the finite fixture allowance
updated, Chromium decoded all 1,141 and rejected all four independent
invalid examples at both URL prefixes. All 16 browser cases passed.
The production-built UI passed the indexed read, durable job observation
and recovery, and database Library/Jobs journeys through owned Caddy,
Basic authentication and SQLite. The database case reopened the process
and exercised restore-hold at both prefixes. The initial indexed and
database fixtures placed assets beneath world-writable `/tmp`. Startup
refused that path, then passed with byte-identical builds beneath a
protected directory. The standalone and protected builds had the same
asset manifest digest (`230f7db3`).

On the same detached assembly, the wheel built and all three locked install
profiles passed. All 16 installed-wheel tests passed. The web checks included
4,828 unit tests, 5,214 tests in the combined component run, 16 sandboxed
browser smoke tests and the Library at 200% zoom and 320 CSS pixels. These
commands ran separately while the default Python suite continued.

Three cases in the assembled Python suite failed before a job attempt was
inserted. Each retained SQLite database showed the original archive inside
the managed mount base. A provider test module had registered another test
module as a global pytest plugin, which changed the storage policy used by
unrelated tests. The application refused the overlapping roots. Collecting
the two affected modules reproduced all three failures. Scoping the provider
fixtures to their owning module allowed the same three cases to exercise
retry after a destination edit and both orderings of the global execution
slot. All 63 cases in the four affected modules passed together. The same
three cases also passed with all 19,202 tests collected.

## Completion evidence

The local delivery is `a7122b92b7dd8842539a6ecee8e8fa69018cf42e`, tree
`6c70da3ea6ea6d34f019713bf98da63df22f339b`. On November 24 the exact
source passed `rtk proxy scripts/check.sh --require-web --with-build`.
The default suite passed 19,150 tests in 6,708 seconds. The three locked
wheel installation profiles, built UI journeys, and 16 installed-wheel
cases passed. All 2,123 tracked inputs matched after the run. The gate
log SHA-256 is `7acb2179c51efcd506abc1e3398850a8163e4297cf48b82d4df3a63149b52e83`.

The two-target installed jobs and stopped-worker reconciliation above used
owned NFS archives. The original production reader continued on 0.3.12.
Its later schema upgrade needs a fresh backup and a stopped writer window.
The target-qualified metadata and reader interfaces belong to STG-005.
