# STG-003: Implement constrained current-host storage realization

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [STG-002](stg-002-target-state-and-placements.md) |
| Owner | Codex |
| Remaining execution | `gpt-6.2-astra` with `ultra` reasoning for architecture, review and critical work, including protected authority, recovery and acceptance. `gpt-6.2-sol` may handle routine implementation and validation. |

## Outcome

Validate and realize approved NFS target bindings without giving the HTTP process arbitrary mount authority.

## Required context

STG-001/002; existing protected helper/protocol/host authorization; `docs/agents/environment.md`, containers/deployment/storage requirements; provider interface design.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Implement typed asynchronous provider operations for approved target sources and deterministic managed mount locations, with idempotent spec-version binding and protected deployment allowlists.
2. Enforce safe NFS options/source grammar, no shell injection/arbitrary paths and no credentials in ordinary DB/UI payloads. Preserve native/rootless/read-only profile restrictions.
3. Inspect host-visible mount identity and expected sentinel before adoption; detect alias/overlapping roots. A missing/wrong mount never falls back to local storage.
4. Probe required hardlink/rename/fsync/reference semantics only through explicit authorized target validation actions; retain explicit copy mode rather than silently selecting it.
5. Separate new-empty initialization from adoption, require confirmation and use existing transactional initialization code. Never initialize an unexplained existing root.
6. Isolate bounded provider work from request capacity and retain evidence for blocked mount operations; do not falsely claim hard-mounted I/O ended when a deadline expired.

## Acceptance criteria

- An approved source can become Ready through the provider with recorded exact binding and observed checks.
- Arbitrary server/export/path/options, wrong identities and local-directory fallbacks are refused.
- Privileged effects are auditable/idempotent and do not weaken confinement to pass tests.
- A blocked provider leaves the rest of the API usable with an honest pending/unavailable state.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Write the human approved-share registration/validation runbook and provider security reference. Include clear prerequisites and do not present NAS-side provisioning as an hfcache feature.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

The table records the source, installed profile and NFS results for this package.
Use real SQLite/process/storage boundaries where the procedure requires them; mocks
do not prove those properties. Full details are in the
[testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Required procedure | Result | Evidence |
| --- | --- | --- | --- |
| Unit | Test source/option/path validation, policy allowlists, operation idempotency and host-mode refusal. | passed | The protected refusal correction passed 231 focused cases and 28 packaging cases. The guarded startup repair passed 514 scoped cases. The accepted candidate passed 79 restricted native and packaging tests. The gate below includes the provider validation and denial suites. |
| Integration | Use isolated helper/provider fixtures for native/rootless bindings and restart/error behavior; real NFS semantics require a separate disposable fixture. | passed | The installed native and stock profiles have separate evidence. See the [stock qualification](#stock-writer-qualification) for the installed selection, original kernel locks, normal retirement and second cohort. |
| Functional | Register and validate two authorized disposable NFS exports through the API/provider. Verify wrong-sentinel, read-only export and missing-mount refusals. | passed | Installed N10 initialized and tested the confirmed new child. The two-target drill retained a healthy HTTP read and Library edit during HFMNT007. The missing mounts returned HFMNT002. The bare read-only export returned EROFS. See the [native qualification](#november-22-native-qualification-and-stock-release). |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed | Release alignment passed for 241 human documents and 42 helpers. The [Storage targets guide](../../../storage-targets.md#register-and-test-a-destination) and [stock enrollment procedure](../../../stock-rootless-registration.md#enroll-and-observe) have installed examples recorded below. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | The November 24 `rtk proxy scripts/check.sh --require-web --with-build` run passed all 28 phases on `a8c6208d` (tree `09177f66`). It recorded 19,057 default tests and 16 installed-wheel tests. Exit 0, zero source drift. Verified receipt SHA-256 `540dd5359b3ac2cea70bf64426ecf29d23835ea0c8830ada20a5e181f9c5db58`. STG-008 owns integrated Stage 3 acceptance. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

The later frozen native issuer run `1b641c10dee0` finished on November 18
with 17,993 passing tests and one teardown error. A fixture closed its original
archive lease while its coordinator thread was still observing a held mount.
The test fixture now joins that thread before releasing any borrowed inputs.
All 26 affected tests passed, including a forced contention case. The earlier
successful source checkpoint and this later failure have separate receipts.

### Earlier installed and NFS prerequisites

The operator authorized choosing the disposable native and rootless profiles
and using both existing writable test exports. A fresh offline CentOS Stream
10 guest ran the native system service with a dedicated account, no added
memberships, zero capabilities and the required proc settings. The kernel
reported its primary GID 61185 in the supplementary group vector. The
original schema-1 issuer approval refuses that vector. The resumed source
adds a schema-2 approval for the exact test unit, primary GID and selection
epoch. The prerequisite probe ran as `unconfined_service_t`.
An unassigned numeric UID failed at systemd's USER step (217). The guest
stopped both units and exited. The guest receipt digest is
`aaba76627be931c887b870f7f83216510ce3381373918461c376f1687d0b2022`.

A fresh enforcing guest installed the 7,101-entry capsule on its local disk,
selected a new schema 15 SQLite database at the original lock inode and
verified the Root bootstrap epoch. The protected artifact reader refused the
writer-built capsule. The guest's eight OS library roles and loader cache
differ from its manifest. A separate boot matched the guest's library bytes
to its RPM database, including the newer libgcc basename. The capture receipt
is `883e4add6af6aa0bdfa08b1763feb85687abd09fb998e00ae9e6248f16454f1b`.
Both boots used owned overlays and disconnected network interfaces.

In a separate enforcing guest, rootless Podman ran the keep-id writer at
981:981 as PID 1 with a read-only provider projection. The repository SELinux
module supplied the writer and helper domains. Its policy rejected the
required `hfcache_host_helper_provider_custody_t` socket context with
`EINVAL`. The guest closed both prerequisite containers and exited. The
receipt digest is
`09373c600d8c576d7f671b64953877b074b798ed4ab59282985e4d6f18a9f136`.
Neither guest launched the product issuer or accessed NFS. Commands, guest
inputs, serial logs and results are under
`.scratch/stg-003/{native,rootless}-installed-guest-20261118/`.

- **Installed native administration** passed on disconnected CentOS Stream 10
  with the July artifact and its independently measured loader closure. The
  enforcing system service ran as 61185:61185 with zero capabilities. Its Unix
  HTTP endpoint registered the two approved fixture bindings, refused an
  incorrect host, origin, credential role and missing mutation intent, and
  preserved both target/spec version 1 rows in SQLite. Readback after stop
  confirmed the original archive remained absent, the unit cgroup was gone
  and all three fixture locks were free. The provider was disconnected in
  that administration test. The successful guest receipt is
  `da598fe2c909e97033109246be13d6d54584809485bda0a4c42e972cf3464542`.
  An earlier fixture under `/var/lib` failed at systemd's EXEC step (203).
- **Installed native lock registration and retirement** passed in a separate
  enforcing schema-16 guest. The earlier schema-15 receiver published its
  socket 152 seconds after the service qualified and missed the issuer's
  30-second discovery window. The named successor received both original
  lock descriptors. It retained them until the exact pidfd signaled exit,
  systemd reported the service inactive and its cgroup disappeared. An
  independent lock acquisition then succeeded. The guest receipt is
  `2cb64f40361aef7a792e1d99b97eed0d1391bcc2addedc583c4faf13b6b92471`.
  Another disconnected guest assembled all five approved programs in the
  installed provider service, started its single idle coordinator and drained
  it. Its receipt is
  `7d89e5c41f22d3b175ea0355ae3701e25b010af5b435c7a7ee34b4919d3f953b`.
- **Joined native provider readiness and administration** passed in an enforcing,
  disconnected schema-16 guest. The selected writer offered its two original
  locks to the provider. Its authenticated Unix API then advertised provider
  operations, registered both fixture specifications at version 1 and enforced
  the four HTTP denial cases. After the provider drained, the supervisor
  stopped the exact writer via its pidfd and the provider verified exit and
  cgroup removal before releasing the locks. Independent readback found both
  targets, zero admitted provider operations, both units inactive and all
  three locks free. The guest receipt is
  `df3244d85cf84512133678ceebe557af493be902f8f2ef40e49acb9223ffba6d`.
  An earlier guest refused the registration socket's group ownership. The
  passing guest used the writer's primary group for the disposable broker and
  retained the same capability bounds.
- **Installed rootless broker identity** passed for the original peer pidfd
  and both messages in an enforcing Podman keep-id container. The independent
  broker and helper used their protected socket and stopped cleanly. The
  broker's independent reads of the writer's process root and namespaces
  returned a permission error. Original lock transfer and operation-time
  confinement remain open. The guest receipt is
  `b670c8d4c6edb41fecb0ec74735ff35575c0f31292e6c6d4870cc892c73a221b`.
  A subsequent capless witness read seven process files through descriptors
  preopened by systemd, verified the intended writer's process birth and
  observed its pidfd signal exit. Its receipt is
  `a03eaf36828fd9fa8812bb58bfe9eb917f4b94d40a07171af1e21a412d95b02c`.
- **Server-read-only refusal** requires an existing authorized client-visible
  export and owned archive UUID, effective server policy for the actual client
  and mapped identity, and the confined typed probe and stopped receipt. The
  two supplied exports accepted writes.
- **Live outage isolation with both targets mounted** requires the installed
  selected provider's exact managed mount and drain custody. The operator
  fixture runs each authorized export to physical closure before the next one.
  A second control-only run observed each owned child on the same NFSv4.2
  server at `192.168.10.4:2049`. The two full filesystem ID pairs were
  `(1230591950892639777, 0)` and `(12764946079948592686, 0)` in export
  order. Linux reused mount ID 850 and device `0:114` after ordinary unmount.
  The independent postcheck matched both captured mounts, found no remaining
  fixture mount and acquired the original fixture lock. This serial check
  performed zero archive writes. The receipt digest is
  `95646f1ccb517e70b351b273ec839129c83ae370a5c4793308c50977dbd4ae6e`.

## Execution notes and interruption handoff

Activated 2026-11-16 against clean main
`23374156a69581782d2a416030df54aee2b20d6d`, after completed STG-002. Stage2
delivery `ca22614` and its DBJ-010 acceptance remain the predecessor authority;
actual schema14, immutable typed job scopes, protected selected-schema upgrade
and backup/restore boundaries govern this extension. No later task is active.

Initial review retains INV-025/026 and decisions141/165/168/171–174. The
provider must remain separate from the protected legacy administration helper;
SQL registration grants no mount authority. Existing immutable policy/spec
digests and deterministic roots must remain compatible. Provider ownership must
join the existing global mutation exclusion, shutdown, maintenance and restore
holds. An append-only migration, rather than editing migrations13/14, is required
for new durable provider records. Human contracts and any material new decisions
will be updated with their implementing code.

The first concrete safety correction is to stop all writable validation probes
after an expected-sentinel failure: current common preflight proves the mount,
then passes that earlier proof to writable probes even when sentinel validation
fails. Provider mount inspection also needs the mount ID, device, mount root,
source and effective options that the legacy display parser discards. These
changes strengthen existing requirements; a passing source test is not actual
provider/NFS acceptance.

Ephemeral assignments, current commands and interruption details live in
`.scratch/stg-003/current-handoff.json`. Three read-only design reviews and the
bounded host/guest prerequisite inventory are retained beneath that root. The
NAS resolves and NFSv4 RPC responds; client export syntax, permissions and
bindings remain unverified until actual constrained-provider testing. Neither
development export has been mounted. Production mounts, existing guests, NAS
configuration, host security, deployment, publication and schedules are unchanged.

The initial cleanup recovered about2.97GiB while preserving source, original
controls, all VM disks and acceptance/failure records. Its exact retired fixture
locators are in `.scratch/cleanup-audit-2026-11-16/completion.json`. Future tests
regenerate their own inputs in fresh owned roots; they must not reuse missing
historical data beside retained sidecars.

2026-11-16 implementation checkpoint: sentinel-gated preflight, protected optional
archive-child/init policy compatibility, strict private protocol, exact mount/root/
sentinel identity, a separately sealed SQL provider lane and shared reservations
are integrated. Legacy placeholders remain immutable/inexecutable; protected
retained-inert review can clear their execution hold without inventing historical
outcomes. Runtime, maintenance and backup inspect schema15 provider graphs, while
legal predecessor jobs/placeholders above today's admission cap remain backupable.
The first review incorrectly introduced a new default job cap into backup; this
was corrected and real schema14 >256MiB history verifies before/after fixture15.

The separate manager adapter uses fixed bounded system-manager commands, retains
original transient-unit provenance/jobs/uncertainty, and permits a later product
policy to validate/unmount the same exact resource without altering earlier
admitted work. Internal initialization control derives only the approved parent
export and deterministic hidden mountpoint from a fully confirmed init request;
no public wire-purpose/path field was added. It grants no owned-child creation,
payload drain or stopped-custody capability.

Protected bootstrap foundations now reject wrong host/boot/controller epochs,
unqualified caller-thread namespaces, remote/hidden mount ancestry, substituted
lock parents and expired/reused local leases. Review found and corrected missing
self/thread mount-namespace proof, hidden-ancestor handling and a no-follow lock-
parent gap. The host-view foundation deliberately does not qualify a private
native/rootless service namespace or authorize removing confinement. An initial
review-lane Ruff change introduced Python3.14-only exception syntax; the corrected
source was rechecked by actual Python3.12 isolated compilation/loading.

Unprivileged validation requires exact immutable product-policy and complete
physical-inventory digests on its live global guard. It revalidates target identity
before/after each common write probe and emits bounded native-compatible evidence.
It refuses init/unmount before target I/O because protected creation and drain
orchestration are separate unfinished work. Successful manager or identity facts
alone cannot become Ready or terminal SQL completion.

**Activation remains held:** executable migrations still stop at14 and the HTTP
resource profile still advertises provider operations/target execution unavailable.
Broker transport/authenticated peer, durable protected effect journal, actual
process custody, owned-child initialization, runtime provider scheduling/drain,
complete restore effect reconciliation and installed profile qualification are
not yet implemented end to end. Both supplied NFS exports remain untouched. There
is no STG003 or stage acceptance, and no later task is eligible yet.

Integrated command evidence (all prefixed `rtk proxy uv run --locked --extra server
--extra mcp`; fresh basetemps/logs under `.scratch/stg-003/`):

- `pytest tests/unit/test_storage_provider_protocol.py tests/unit/test_storage_provider_schema.py tests/unit/test_storage_provider_state.py tests/unit/test_storage_provider_shared_budget.py --basetemp=.scratch/stg-003/integrated-provider-3`: actual62583 exit0,135 passed236.98s.
- `pytest tests/unit/test_storage_provider_recovery_validation.py --basetemp=.scratch/stg-003/recovery-integrated-1`: actual54097 exit0,13 passed16.45s. Isolated revised recovery patch retains68 cases and legal >256MiB predecessor job history.
- `pytest tests/unit/test_storage_provider_manager.py tests/unit/test_storage_provider_protocol.py tests/unit/test_storage_mounts.py --basetemp=.scratch/stg-003/manager-integrated-1`: actual5777 exit0,316 passed1.85s.
- `pytest tests/unit/test_storage_provider_bootstrap.py tests/unit/test_storage_provider_payload.py tests/unit/test_preflight_provider_revalidation.py tests/unit/test_storage_provider_identity.py tests/unit/test_preflight_sentinel_gate.py tests/unit/test_preflight.py tests/unit/test_storage.py --basetemp=.scratch/stg-003/provider-payload-integrated-1`: actual56021 exit0,307 passed8.69s.
- `pytest tests/unit/test_storage_provider_protocol.py tests/unit/test_storage_provider_manager.py tests/unit/test_storage_provider_bootstrap.py tests/unit/test_storage_mounts.py --basetemp=.scratch/stg-003/control-integrated-1`: actual3654 exit0,430 passed2.40s. This last run binds frozen1300-input source `67a0fa9b9b2a87742053b49bf0e80989d90c5caee18571a1ed84f5327f04328e`; later human documentation edits require a new final source capture.
- `pyrefly check src tests`: actual68456 exit0,0 errors/36 suppressions/86 warnings. Whole Ruff lint87934 and format21498 exit0 (1288 files). These precede the final control/bootstrap method and documentation edits, so final checks remain required.
- `python scripts/check-docs.py`: actual68526 exit0,234 human documents/35 helpers before later wording edits. `manager-live-readonly-1.json` retains exact fixed `systemctl --system ... show` command, actualnot-found property output and successful parsing; this was read-only metadata, not mount/provider qualification.

Human-document dispositions: create `docs/storage-provider.md` as the linked deep
security reference; update `storage-targets.md`, `configuration.md`, `schemas.md`,
`storage-requirements.md`, `security.md`, `cli.md` and `database-operations.md` for
approved scope, guarded probes, strict private formats, diagnostics and historical
preservation. Update INV026/ADR172/173 and add175/176/177 with their implementing
source. Retain all prior histories/legacy recovery requirements; retire no human
page. Current MCP/consumer/browser routes and the fourteen-tool allowlist remain
unchanged because this package has not activated their runtime surface. Final
register/test/select/disable journey and installed examples still require review
against the completed broker/API.

The user's separate follow-up cleanup completed with12.9GiB reclaimed and source
unchanged: `.scratch/cleanup-followup-2026-11-16/completion.json`. It retired141
exact generated/duplicate/temp paths including one superseded disposable VM leaf, keeping
six verified compressed old pytest archives, all source/worktrees/pending patches,
the active VM chain, six other recovery/private leaves and canonical evidence.
Earlier blanket VM-retention/old raw-fixture locators remain historical. Future
tests use fresh roots; no production mount/export/data or host security changed.

2026-11-16 resumed implementation checkpoint: the separate user-authorized cleanup
completed with another41.2GiB observed recovery; its exact45filesystem paths and
228orphan build-image IDs are retained in
`.scratch/cleanup-additional-2026-11-16/completion.json`. Final task completion and
superseding recovery records resolved the earlier holds on six inactive synthetic
VM leaves. Only those leaves were removed; the four-image active chain/seed and
all source/host-side evidence remain. Twenty-two old raw pytest roots are now
retained as compared compressed archives. This supersedes earlier raw-locator
and VM-retention holds, not historical outcomes or production boundaries.

The reviewed inherited child guard and durable root effect journal are integrated.
The worker entry rejects privileged/credential-bearing principals before loading
application code. Original lock borrowing retains the kernel donor and pinned
parent; it grants no stopped custody. The initializer now creates only the absent
approved final child through a proved control mount, preserves every failed
artifact, and requires separate live creator-drain/control-release custody before
the existing sentinel-last transaction at the final archive mount. Its versioned
creation facts are canonical data, never a serialized capability. Actual broker
phase/manifest creation and mounted NFS execution are still unfinished.

Provider REST admission and observation source routes now use the same target
owner and sole SQL writer. Recognized operation submissions participate in
config-write authorization before body reception. Admission returns202 and an
exact observation locator; it performs no mount/target/Hub/provider call. Replay
precedes mutable target lookup and retains frozen intent. Normal runtime startup
still selects no provider owner and truthfully reports the capability unavailable;
neither schema15 nor an installed profile is activated by these handlers.

Additional actual commands use the same `rtk proxy uv run --locked --extra server
--extra mcp` prefix and fresh roots beneath
`.scratch/stg-003/guard-journal-integration/`:

- `pytest tests/unit/test_storage_provider_child_guard.py tests/unit/test_storage_provider_worker.py tests/unit/test_storage_provider_journal.py tests/unit/test_storage_provider_payload.py --basetemp=.scratch/stg-003/guard-journal-integration/pytest-main`:124passed5.76s, actual2236exit0; `tests.log`.
- `pytest tests/unit/test_storage_provider_bootstrap.py --basetemp=.scratch/stg-003/guard-journal-integration/bootstrap-borrow`:80passed0.42s, commandexit0; `bootstrap-borrow.log`.
- `pytest tests/unit/test_storage_provider_api.py tests/unit/test_storage_targets_api.py --basetemp=.scratch/stg-003/guard-journal-integration/api-provider`:17passed47.67s, actual88806exit0; `api-provider.log`. These are real TCP/SQLite source fixtures, not broker/NFS acceptance.
- `pytest tests/unit/test_storage_provider_initialize.py tests/unit/test_storage_provider_payload.py tests/unit/test_storage_provider_child_guard.py --basetemp=.scratch/stg-003/guard-journal-integration/init-main`:127passed3.53s, actual7042exit0; `init-main.log`. These use actual owned POSIX transactions with explicit mount vectors. Later creation-schema/golden additions require rerun.
- `pyrefly check src tests`:actual12150exit0,0errors/37suppressions/89warnings; `types-main.log`, before the later creation-schema/golden additions. Initial lint findings and their corrections are retained; final lint/format/types/docs checks remain pending.

These focused runs overlap; their counts are not a whole-package aggregate.
The current handoff records exact current source and remaining validation. All
three parallel agents stopped at an account usage limit. Root confirmed their
processes stopped, preserved their isolated worktrees and continues sequentially.
The initializer's reviewed two files are integrated. The private transport is a
partial unintegrated module without tests; the executor worktree contains a plan
but no implementation. Neither partial result is acceptance evidence.

Human-document dispositions additionally update `api.md` for SQL-only operation
admission/observation and authorization, `schemas.md` for complete frozen product
policy and private versioned creation facts, and `storage-provider.md` for the
broker's no-SQL policy boundary. The canonical runbook still needs review against
the completed broker. Required actual two-export/provider, installed confinement,
restart/drain/restore and final strict gate checks remain unperformed. No later
task is eligible and no STG003/stage acceptance follows.

Latest source validation supersedes the preceding pending-source-check notes:
the combined guard/initializer/API/model suite passed742 cases in58.89s,
actual15967exit0, on frozen1,310-input source
`d9164551ca33af48b8d762d84bd51218a173fc18e19753e63a79299f7babe988`
before/after. The private creation schema/golden is included in that run.

Root completed and integrated the interrupted private transport module. Actual
local socket/process tests cover exact peer/kernel sender credentials, inherited
socket misuse, unexpected passed descriptors, partial/oversized frames, observation
timeouts, retained dispatched callbacks, endpoint collisions and descriptor reuse.
Review found raw pidfd lifetime/double-drop gaps and session reuse after partial
frames; these are corrected. The first positive connection failed because Python
rejects a4096-byte security-label read; the supported1024-byte bound fixed it
without relaxing labels or credentials. Initial failure/diagnostic logs remain.

The integrated transport/protocol/bootstrap/journal/worker suite passed275 cases
in10.84s, actual25554exit0, on frozen1,312-input source
`c9608576560ea56d7aba60acad6cda18b07e82c3aaefee53d595f8a9bb5de4bc`
before/after. It overlaps the742-case run and is not additive. Full Ruff lint5078,
format83381, Pyrefly83678 and documentation32803 all joined0; types report0errors/
37suppressions/90warnings and documentation234human pages/35helpers. Exact commands
and logs live in the current handoff and `guard-journal-integration/`.

Actual host `/usr/bin/python3.12 -I -S -B` loaded the standard-library transport
closure and exchanged a real owned Unix session/credential frame as login UID1000,
without Pydantic, SQLite, FastAPI or Hub imports. An initial smoke used the wrong
decoder symbol and failed before effects; the public decoder corrected it. This
is compatibility/component evidence, not privileged broker, installed profile,
effect fencing or NFS qualification. `transport-runtime312.json` retains scope.

The normal runtime capability remains unavailable and executable migrations still
stop at14. Next implement the actual protected delegated-cgroup/gated payload
supervisor and phase manifest/creation custody, combine manager/executor stop
proofs, then wire single-lane broker/runtime/restore. Required actual two-export
checks and the full package/stage gate remain unperformed. No later task is
eligible; no STG003/stage acceptance follows.

The concrete protected cgroup backend is now integrated. It qualifies the actual
host cgroup2/system-service ancestry, retains the original lease and leader
pidfd/birth, and checks UID/GID/groups/no-new-privileges/capabilities before the
application gate. Unknown creation artifacts hold new work. Kill is a request;
only a joined original leader, empty original cohort and exclusive cgroup removal
mint its process-local component fence. This does not supply combined manager/
executor/SQL custody or activate the provider.

Two bounded Root-owned transient-service probes captured the standard-library
TCB into new Root-owned local fixtures before imports. They ran no application,
NFS, mount, archive or network work. The first passed on cgroup source
`79e1830ad01365b4ee501184cef731bbe2f2628cd286eb5abb12decc0357574f`.
The revised backend, source
`5b8b64c65b93e8be1391505b7ee76ada7253aa681dbe3dab9fb57978a993bacf`,
passed both live-leader and surviving-descendant cases, refused ancestor migration
and same-operation replay, and retained the original mutation lease through the
empty/removal fence. Actual leader exit with a live descendant refused fencing.
Both new services exited0 and were collected; subsequent system-manager queries
showed not-found/inactive/dead, MainPID0 and no cgroup. No existing service or
security setting was changed. These are actual kernel component checks, separate
from unfinished installed provider/profile/NFS acceptance.

Exact commands, full frozen plans, Root-captured source hashes, results and
post-service observations are retained in
`.scratch/stg-003/executor-next/kernel-v1-receipt.json` and
`kernel-v2-receipt.json`; the latter's command output is
`kernel-v2-command.log`. Each command uses `rtk proxy sudo -n systemd-run` with
its unique `hfcache-storage-provider-test-<12hex>.service`, fixed Python3.12
Root-captured runner, no-new-privileges, one owned cohort,30s RuntimeMaxSec and
bounded task/memory limits. No manager mount unit uses automatic collection.

Main-tree checks use the usual `rtk proxy uv run --locked --extra server
--extra mcp` prefix. The cgroup/bootstrap/child-guard/worker suite passed153 cases
in4.15s, actual83428exit0, with fresh
`--basetemp=.scratch/stg-003/executor-next/pytest-cgroup-main`.
Full Ruff lint89539, format42544, Pyrefly44966 and documentation91787 all joined0;
types report0errors/37suppressions/90warnings and docs234human pages/35helpers.
These runs bind the unchanged1,314-input source before/after,
`7bbbd06cbaf1b9712e585d0ccd1f9fa4ed48d5af6a1d4be67f0a1db62314c72b`.
Logs and captures live under `executor-next/`. ActualPython3.12 syntax also passed.
The isolated initial scoped run passed9local proc/pidfd/file-refusal cases.
Counts overlap previous commands and are not a package total. ADR177 and the
human provider security reference now explain the concrete cohort mechanism and
its limits; INV026 remains unchanged because this enforces its existing drain
requirement. The complete gated launcher/broker/phase producer remains next.

The captured two-gate stdlib stage is now integrated, with a closed private
schema1 inherited launch document and golden example. It accepts descriptor
numbers only, drops real/saved/effective identity and capabilities, and execs
only the fixed unprivileged worker after actual cohort attestation. Root never
imports application code. Complete protected launcher/phase production and
broker assembly remain unfinished.

Actual Root-to-unprivileged testing exposed two assumptions hidden by login
vectors: inaccessible Root namespace symlinks and directory-read access on an
execute-only protected ancestor. The child now compares its own process/thread
namespace with the Root-qualified sealed host identity, retaining actual donor
pidfd/birth/Root UID/single-host `NSpid`. Existing-process PID namespace membership
is immutable; Root bootstrap still proves actual host/PID1 before sealing.
No-follow `O_PATH` traversal permits pinned metadata without widening permissions.
ADR177 records the reasoning/primary Linux references; new unit regressions cover
foreign/nested process IDs and search-only ancestry. Actual Root parent/child/
namespace checks passed. No permission, SELinux or systemd setting was weakened.

First handoff83415exit1 reached the fixed worker and refused its guard. The
separately captured unprivileged diagnostic1168exit1 located the directory-open
PermissionError, without adding a production/source diagnostic surface. Failed
runs/manifests remain retained. Corrected non-diagnostic93768exit0 used unchanged
Root-captured stage
`9c1974aff43bbb1b81bfeccc3a6dcda5e49c247e19abd66c36da7b9086f42a79`.
It passed actual UID/capability gates, the real worker's inherited Root guard,
missing-mount refusal before probes, clean application environment, actual join,
empty/removal fence and retained original mutation lease. The result was
unavailable/HFMNT016, never Ready. No NFS, archive, production data or SQL was
touched. Empty inventory described only this independently owned fixture
controller, never production.

Exact commands/plans/results and collected-unit observations are retained in
`.scratch/stg-003/executor-next/kernel-v3-receipt.json`,
`kernel-v4-receipt.json` and `kernel-v5-receipt.json`, with command logs alongside.
V5 app source was unchanged1,314-input
`fc9456532f8acefaa96a362b505edde477dd6babf668bd28c04f943c477ae9d9`
before/after; Root TCB hashes are separately retained. Each run created a new
bounded owned transient unit. Later diagnostic/corrected runs reused only the
retained protected local fixture TCB/bootstrap/lock, with fresh operation/owner/
manifest names, overwriting no failure. All three later showed not-found/inactive/
dead, MainPID0 and no cgroup.

The final stage/guard/cohort/bootstrap/worker/payload suite passed219cases6.11s,
actual11747exit0, with fresh
`--basetemp=.scratch/stg-003/executor-next/pytest-stage-main` and the usual
`rtk proxy uv run --locked --extra server --extra mcp` prefix. Ruff lint36261,
format(command98c7d9), Pyrefly68179 and documentation20491 all joined0; types
report0errors/37suppressions/90warnings, docs234human pages/35helpers. Exact
commands/logs are in the current handoff and `executor-next/stage-main-*`.
Unchanged1,317-input source before/after:
`53c191f4f040312952036ac35fd60a7995d2b0fd5a81766513de0fed5b870cc5`.
The isolated stage first passed28cases; integrated golden coverage raises its
module to29. Initial positional-only OS API type failure and both actual failed
runs remain retained. Counts overlap and are not a package total.

Human-document dispositions update `schemas.md` with the private launch reference/
golden and `storage-provider.md`/ADR177 with the gated stage, namespace proof and
search-only traversal. INV026 remains unchanged: these enforce its existing
confinement/drain requirements. Schema14, unavailable normal provider capability
and untouched supplied exports remain. No full package gate or STG003/later-task
acceptance follows. Next assemble protected manifests/phases, executor and broker
with combined manager/cohort custody, then runtime/restore and actual two-export
qualification.

The production validation-manifest writer is integrated, using the existing
protected local `runtime_directory/payloads` directory. It requires the exact
current-process journaled request/epoch, actual original lease and explicit full
physical inventory; no default empty inventory, SQL lookup or missing-directory
initialization is introduced. Its native inventory codec matches the actual
application digest/inode representation. Partial/unknown publications remain;
retirement requires an actual matching cohort fence and already journaled native
outcome. Input close never unlocks the original lease or proves stop. Initialize
phase manifests/creation custody remain unfinished.

Actual Root probe67195exit0 exercised this writer with the captured stdlib stage,
real unprivileged worker/guard and missing-mount refusal before probes. It refused
input retirement before journaling, retired only the exact fenced input after the
native outcome, refused completed-request reissue and retained the original
mutation lease. The new owned service was collected; subsequent system-manager
state was not-found/inactive/dead, MainPID0 and no cgroup. It used no NFS, mount,
archive, production data or SQL. The exact command, typed request, Root-protected
capture plan, native outcome/evidence and post-unit observations are retained in
`.scratch/stg-003/executor-next/kernel-v6-receipt.json`,
`kernel-plan-v6.json` and `kernel-v6-command.log`. Root-captured source equals
integrated bytes: manifest
`fb27f40d9d1c21188132820917faab5ed8640084df97df44b99fe28a66d3dc6f`,
journal`d2ee7f5b8e5a166be81180b68213ee03992e1e7625e4fd56212e611eeab05d08`.
No installed provider/profile/SQL/NFS acceptance follows.

The main manifest/journal/stage/child-guard/cohort/worker suite passed150cases in
10.02s, actual48764exit0, with the usual
`rtk proxy uv run --locked --extra server --extra mcp` prefix and fresh
`--basetemp=.scratch/stg-003/executor-next/pytest-manifest-main`. Full Ruff
lint22065/format47469, Pyrefly37743 and documentation89364 all joined0; types
report0errors/37suppressions/90warnings and docs234human pages/35helpers. Logs and
exact commands live in the current handoff and `executor-next/manifest-main-*`.
Unchanged1,319-input source before/after:
`7e6f0b5d29dbca38ee08aca6adfc5f97b562b3972c3f3375e106e0caad25a88f`.
The isolated manifest/journal run passed43cases4.41s, actual37241exit0. Initial
scoped lint/type findings remain in command history and were corrected without
waiving checks. ActualPython3.12 compile passed. Counts overlap prior commands.

Human dispositions additionally update the provider security reference and ADR177
for journal-bound manifests, explicit inventory and fence-bound input retirement;
INV026 is enforced without changing its requirements. Next implement the actual
production executor's retained-child/deadline/custody lifecycle and protected
launch/profile assembly, then initialization phases and combined manager/SQL
custody. Schema14/unavailable provider, untouched exports, no package gate or
acceptance, and the original full STG001–008 objective remain unchanged.

Confinement review identified that UID drop and cohort fencing alone leave a
service account's unrelated files/manager sockets accessible. Decision178 now
specifies mandatory per-process Landlock ABI6 plus an architecture-checked fixed
syscall allowlist before the application gate, supplementing unchanged existing
SELinux/native/rootless hardening. INV026's requirements are unchanged. A read-only
kernel query observed x86_64/Landlock6 with the existing LSM stack; `getenforce`
returned Enforcing. No global setting, policy, service, mount or NFS changed.

The stdlib sandbox primitive is integrated. Actual disposable child tests under
Python3.12 and3.14 permit owned reads/write/fsync/fchmod/hardlink/rename and deny
unrelated reads, proc-magic-link reads, writes to read-only trees, TCP/Unix socket
creation, io_uring and unknown syscalls. The x32 bypass attempt is killed; core
dumping is disabled in that owned child. Parent permissions/sockets remain
unchanged. These local kernel tests do not qualify immutable code/read-tree
approval, Root-stage integration, installed profiles or NFS behavior.

The first standalone probe failed before enforcement because its writable tuple
was malformed; `sandbox-trial-1.json` remains. The corrected actualPython3.12
probe passed in `sandbox-trial-2.json`. Initial pytest collection failed on a
Python3.14 ctypes packed-layout deprecation. Explicit Linux UAPI packed bytes
replace that implicit layout, retaining warnings-as-errors. Subsequent isolated
four-case enforcement runs passed; exact logs/source remain under
`.scratch/stg-003/executor-next/sandbox-unit-*` and `sandbox-plan.json`.

Main sandbox/manifest/stage/child-guard/cohort/worker validation passed126cases in
5.75s, actual83695exit0, with the usual
`rtk proxy uv run --locked --extra server --extra mcp` prefix and fresh
`--basetemp=.scratch/stg-003/executor-next/pytest-sandbox-main`. Ruff lint31052/
format90808, Pyrefly6366 and documentation82946 all joined0. Types report0errors/
37suppressions/90warnings; docs235human pages/35helpers. The unchanged1,322-input
source before/after is
`80920ff72a0bba41a9659095fec1c2f0d328d9be23acce0ae96cd9277a1480a9`.
Exact commands/logs and scope are in the current handoff and `sandbox-main-*`.
Counts overlap previous commands. The private launch format still needs its
mandatory sandbox version and the complete retained-executor lifecycle; old
component-launch evidence grants no installed-profile authority. Normal provider
activation remains unavailable/schema14, supplied exports untouched and all
required full-package/NFS/later-task checks pending. Human dispositions update
the provider security reference, invariant links and ADR index/177/178 together.

Private launch2 and actual sandbox integration are now implemented. The fixed
stage requires approved read trees and three distinct Root-owned readonly
helper-source descriptors/hashes. It proves their local filesystem, captures all
bodies before compiling any and imports no application code as Root. Initial
host/user/PID/mount namespace checks remain mandatory. Exact frozen-request NFS
binding determines any write rule; a missing/bad mount grants none. After UID/
capability drop it installs Landlock/seccomp, then declares readiness for the
supervisor's application gate. Version1 is refused; historical captures remain.

Actual Root probev7(command84fab3exit1) passed sandbox/gate attestation but failed
CPython entropy startup. An owned unprivileged exec/strace diagnostic proved this
build opens `/dev/urandom` even though getrandom works. A fixed read-only rule for
actual character device1:9 corrects it without a broad device grant or fixed hash
seed. Probev8(command152262exit1) then reached editable-import discovery, which
needs the package parent readable. The owned fixture's approved code tree changed
from `src/hfcache` to `src`; no project/home-wide access was granted. These mutable
development trees remain component evidence, not immutable installed artifacts.

Corrected v9(actual15203exit0) passed the captured Root stdlib stage, active
Landlock/seccomp, real unprivileged worker/guard, missing-mount refusal before
probes, actual joined/empty/removed cohort, journal-required input retirement,
completed-request reissue refusal and retained original lease. No NFS, mount,
archive, production data, SQL or network action occurred. All three new owned
units were later not-found/inactive/dead with MainPID0 and no cgroup. Exact
commands, source/capture plans, results and failure artifacts are in
`.scratch/stg-003/executor-next/kernel-v7-receipt.json`,
`kernel-v8-receipt.json`, `kernel-v9-receipt.json` and associated plan/command logs.
`sandbox-exec-trace-1.*`/`sandbox-exec-probe-2.*` retain the entropy diagnostic and
successful exec correction. Actual captured stage source equals integrated
`502be6bc8b4d41960078e1cab1a1b8e9fdf469d9f5063a7610f2a00cd2681200`;
sandbox source equals
`6196490248bc409bbb08185cc96c4bfe871e7d0ee93ea19f3081cde563b38c08`.

The isolated stage/sandbox suite passed45cases1.41s, actual2193exit0. It includes
new required-input/descriptor/hash rejection and actual3.12/3.14 exec/entropy/
inherited-restriction checks. Initial scoped nested-type/lint findings were fixed,
not waived. ActualPython3.12 compile passed both modules. Main combined stage/
sandbox/manifest/child-guard/cohort/worker suite passed138cases5.55s,
actual85633exit0, under the usual `rtk proxy uv run --locked --extra server
--extra mcp` prefix and fresh
`--basetemp=.scratch/stg-003/executor-next/pytest-stage2-main`. Full Ruff lint
(command1dd024)/format(command18b52b), Pyrefly37777 and documentation77667 all
joined0. Types report0errors/37suppressions/90warnings; docs235human pages/35helpers.
Unchanged1,322-input source before/after:
`065ef1c29dc0337f4631bd9579d2c0fef052fac56d5df58776a9ad97c0e44c78`.
Exact commands/logs live in the current handoff and `stage2-main-*`; counts
overlap previous commands. Human dispositions update `schemas.md`/private golden,
provider security and ADR177/178 together; no archive or public protocol changes.

Next implement protected program/launch ownership and retained executor lifecycle
with bounded output/deadlines. Never release original-OFD custody or unmount while
the actual cohort/manager is live or unknown. Initialization phases, combined SQL
custody, runtime/restore, installed native/rootless qualification, both actual
NFS exports and full gates remain unfinished. Schema14/provider-unavailable and
all publication/deployment/production boundaries remain; no package acceptance.

Retained cohort/drain custody is integrated on frozen1,322-input source
`33f1c4c52015a1f7839a261df1aef0df2b8b227c634f2773a05ec81873360895`.
The metadata/stop guard permits drainage under an authority hold while still
checking protected bootstrap, host namespace, original lock ancestry/inode and
actual kernel donor/flock. New admission, attachment, descriptor loans and gate
release retain strict selected-authority checks. The cohort owns the application
gate writer and loans only its reader; one-shot release additionally requires
actual UID/GID/NNP/capability/seccomp attestation. Abort closes an unreleased
writer without claiming stop. Actual leader join/pidfd exit/empty cgroup/exclusive
removal remain mandatory, including a stage failure before privilege drop.
Constructor failure closes acquired gate descriptors and retains unknown
artifacts. Human provider guidance and ADR177 are updated; INV026 remains intact.
No archive/public schema or execution-concurrency change follows.

Actual owned Root probev10(command5795ceexit1) rejected an incorrectly canonicalized
fixture digest before payload start. Probev11(command6e1d8bexit1) rejected a launch
fixture missing its canonical newline before Ready. Its obsolete-input diagnostic
expectation was also corrected before rerun. Both failures and exact captured
Root sources remain in `.scratch/stg-003/executor-next/kernel-v10-receipt.json`
and `kernel-v11-receipt.json`, with preparer/plan/command records. No parser,
permission, confinement or security check was relaxed.

Corrected v12(actualsession95760, command0eaa59, joined0) passed the owned gate,
mandatory sandbox/privilege attestation, actual worker/guard missing-mount path,
native journal outcome and matching manifest retirement. Its second actual fixed
stage failed before application readiness and drained under a changed protected
authority barrier: new effects remained refused; abort did not claim live work
stopped; a separate contender could not acquire the original flock; actual join,
pidfd exit, empty cohort and exclusive removal supplied the cohort fence. The
original lease remained valid for metadata while refusing new effects. Exact
commands/results are in `kernel-v12-receipt.json`. All three owned units later
showed not-found/inactive/dead, MainPID0, ControlPID0 and empty ControlGroup.
Both fixture archive roots remained absent. No NFS/mount/NAS/archive payload/SQL/
installed-profile qualification occurred. Captured bootstrap
`d99d829ee0dcab220a293e46737706e4614ccbb31072a21f4b2f6f453718415d`
and cohort
`dab6cb82a1159b3dbf38f9c55b434ba215d3307351e435133168eca9190b56da`
equal integrated bytes. Read-only review found no blocking regression and
identified the fixture mistakes. Pre-Popen/pre-registration attach failure still
requires retained lease/cohort/Popen handles; abort cannot invent a leader fence.
Stale isolated files outside this three-file integration were not copied.

Isolated bootstrap/cohort validation passed91cases0.55s(actual80627exit0).
Main bootstrap/cohort/stage/sandbox/manifest/journal/child-guard/worker/payload
validation passed280cases11.76s(actual54806exit0), using the usual
`rtk proxy uv run --locked --extra server --extra mcp pytest` prefix and fresh
`--basetemp=.scratch/stg-003/executor-next/pytest-retained-main`.
Ruff lint8a41ab/format0702a2, Pyrefly23855 and documentation50224 all joined0.
Types report0errors/37suppressed/90warnings; docs235human pages/35helpers. Source
before/after is unchanged and counts overlap prior runs. Exact commands and logs
are in `retained-gate-integration.json`, `retained-main-*` and current handoff;
`rtk git diff --check` passed. Initial scoped lint findings were corrected without
waivers. This is component validation, not a full task gate or acceptance/commit.

Next implement protected program/launch ownership and actual retained executor/
broker lifecycle, including bounded nonblocking output/observation and retained
original-OFD custody on failed/unknown launch. Initialization phases, combined
manager/cohort-to-SQL custody, runtime/restore, immutable installed artifacts,
native/rootless qualification, both actual NFS exports and full gates remain
required. Executable schema14/provider-unavailable remain and migration15 is
unwired. Both supplied exports remain untouched; all existing stage/production/
publication/deployment boundaries remain unchanged.

Protected program, paired launch production and retained validation execution are
integrated on frozen1,326-input source
`1464afa0bb0eefd533611d6411ce1d3e2c63ffd6756627c24a923f819a389104`.
The program configuration binds exact current controller/selection/profile and
Root readonly local source hashes; every body is captured before any FD loan.
Root executes only the retained stage FD through fixedPython3.12; that descriptor
is closed before application exec. Private launch2 bytes stay unchanged. The
manifest store reserves future companion file/byte/name space and produces the
exact sealed launch document from actual borrowed descriptors. The new executor
retains one real Popen/cohort, bounded nonblocking pipes and a duplicate of the
same original lock OFD through live, overdue and uncertain observations. It never
releases the caller's original lease or supplies manager/SQL stopped custody.

An actual matching cohort fence and bounded pipe EOF precede a native observed
result or truthful HFMNT018 payload refusal. Matching journaled outcome and fence
then permit exact local input-pair retirement, including retained metadata cleanup
under a hold. No archive I/O authority follows. Partial pre-Popen/pre-registration
failures still retain unknown custody for qualified recovery, rather than invent
a joined leader. Initialization and combined provider stop remain unfinished.

The two-file program packet is retained at
`.scratch/stg-003/program-next/evidence/manifest.json` and its handoff. Exact source
hashes were checked before integration. Agent183case/4.50s focused validation,
actualPython3.12 stdlib-only import/decode and full types/lint/format passed. Its
initial42/43 and178+1 failed runs exposed wrong Ruff-target syntax; those attempts
remain and were corrected without a compatibility waiver. Initial Root scoped
lint/type findings were also fixed, including bytes/bytearray type narrowing.

Initial complete Root probev13(actual16179exit0) passed both normal worker and
held-before-app cases. Subsequent read-only review found a partial pipe leak,
possible blocking reads after partial setup and lock-order inversion. The source
now closes partial allocations, refuses unqualified blocking reads, follows
owner/store/lease lock order and rejects foreign PIDs before inherited mutexes.
Review also identified that a child could unlock its inherited shared-OFD flock.
Payload seccomp now denies flock entirely; actual3.12/3.14 child tests attempt
unlock/relock through inherited and duplicated FDs, proving an independent
contender remains blocked. Guard validation requires no flock syscall. V13 is
historical component evidence, not a substitute for the corrected source.

Fresh v14(actual89052exit0, command98a38d) passed the complete current production
program/manifest/launch/executor path in both cases. A deadline expired while the
actual leader was still live without releasing its original flock. Concurrent
execution and early retirement refused. Normal worker observed the absent mount
before probes; a changed authority barrier refused app release and produced a
native refusal only after actual join/pidfd exit/empty/removed cohort. Exact
journal outcome preceded retirement of both sealed input files. Caller original
lease stayed held. Both owned roots remained absent and no NFS, manager, SQL,
installed-profile or production acceptance occurred. Twelve captured Root source
hashes, exact commands/results and failures are retained in
`executor-next/kernel-v13-receipt.json`, `kernel-v14-receipt.json` and associated
plans/preparers/command logs. Both owned units subsequently showed not-found/
inactive/dead, MainPID0, ControlPID0 and empty ControlGroup; payload input lists
were empty after exact retirement. No existing service or mount was changed.

Main program/executor/bootstrap/cohort/stage/sandbox/manifest/journal/child-guard/
worker/payload suite passed338cases12.44s(actual19484exit0), with the usual
`rtk proxy uv run --locked --extra server --extra mcp pytest` prefix and
`--basetemp=.scratch/stg-003/executor-next/pytest-executor-main`. Earlier focused
145/105/110 and17case inherited-lock/pipe tests passed; counts overlap. Full Ruff
lint51059/format2609, Pyrefly13743 and docs94730 all joined0. Types report0errors/
37suppressed/90warnings; docs235human pages/35helpers. Source before/after is
identical. `rtk git diff --check` passed. Exact commands, source identities,
human-document dispositions and limitations are recorded in
`.scratch/stg-003/executor-next/executor-integration.json` and current handoff.
Human provider security, schemas, CLI error taxonomy, database backup boundaries
and ADR177/178 changed together; INV025/026 remain intact. No runtime dependency,
archive/public format, execution-concurrency or legacy identity change follows.

Next finish creation-phase production/custody, actual retained manager/executor/
broker composition and private SQL stopped-custody bridge, journal acknowledgment/
retention, runtime/drain/restore and schema activation only after qualification.
Immutable installed artifacts, native/rootless proof, both actual NFS exports,
required migration/backup/restore/rollback and functional/full-gate checks remain.
STG003 stays in_progress/unaccepted with no commit or full task gate. Executable
schema14/provider-unavailable remain; both supplied shares are untouched. All
production/NAS/security/publication/deployment/schedule boundaries remain.

Initialization phase production and manager-drain source are now integrated.
Private manifest2 carries only initialize-parent/archive/validate with the same
confirmed request/digest, full policy/inventory and required nullable creation
context. Manifest1 remains validation-only and launch2 is unchanged. Parent
creation reports running evidence, not Ready; later producers require actual
stopped creator, exact released control-manager capability and original
bootstrap/message/lease. The archive phase uses the same created empty inode and
existing sentinel-last engine. A stopped initializer and exact initialized
evidence gate the separate final semantic validation. Root-sealed child delegation
retains donor/pidfd/flock and checks control-scope absence in both views before
and after final guarded effects. Serialized facts cannot create a capability.

Stdlib created/initialized evidence codecs preserve existing private bytes and
domain digests. The initialized six-key object has no invented schema, observed
mountpoint or filesystem type. Physical identities/source/options/directories
bind to the frozen intent; actual execution and final validation provide separate
mount proofs. Exact agent packets and dependency hashes were reviewed before
integration: `.scratch/stg-003/creation-codec-next/evidence/manifest.json`,
`initialization-codec-next/evidence/manifest.json` and
`manager-drain-next/evidence/manifest.json`. Their263/308/241case checks, actual
Python3.12 stdlib-only loads and scoped static results remain component evidence.

Manager public control release now requires the exact concrete stopped creator
cohort scope; a refused creator can still drain safely. The manager fence checks
successful stop ordering after actual CLI reaping, exact loaded invocation/job/
control identity, protected prior cgroups and host/executor mount absence. It
freezes the original handle and has a PID-bound pure local commit guard. It is
not whole-provider/SQL stopped custody. Unit GC/not-found, lost invocation or
missing prior cgroup provenance remain held. Actual qualification may require a
protected retained manager connection/RefUnit pin before dispatch; no snapshot,
boolean, timeout or unit-disappearance fallback was added.

Read-only phase review found no capability/request-retarget bypass. It identified
that later-phase manifests were published before common admission checks. All
starts now validate first, retain original-OFD/current execution ownership, then
publish phase inputs; predictable invalid deadlines produce no files, while late
failure stays owned unknown. Stopped intermediate phases retain actual cohort and
journaled running provenance; exact input retirement still needs the matching
terminal operation outcome. Initial agent/scoped lint/type/isolated-import
failures and corrections remain in associated logs, without security or
compatibility waivers.

Actual Root parent probev15(37869exit0) preserved initialize intent and returned
the worker's HFMNT016 missing-mount refusal before directory creation. Current
source v16(94295exit0, command4c6816) repeated that complete producer/worker path,
also rejecting facts-only creation grants and proving archive/final-validation
invalid deadlines publish zero files or execution owner. Actual join/pidfd exit/
empty/removed cohort and journaled outcome preceded exact phase-input retirement;
caller original lease stayed held. Fifteen Root source bodies were captured and
verified. Both roots remained absent, payload-input lists empty after retirement,
and owned units later not-found/inactive/dead with MainPID0/ControlPID0/empty
ControlGroup. Exact commands/captures/results are in
`.scratch/stg-003/executor-next/kernel-v15-receipt.json`, `kernel-v16-receipt.json`
and associated plans/preparers/command logs. No NAS, mount, actual archive
initialization, manager effects/proof, SQL or installed-profile acceptance follows.

The all-provider/mount suite passed1155cases317.46s(actual37276exit0):
`rtk proxy uv run --locked --extra server --extra mcp pytest
tests/unit/test_storage_provider*.py tests/unit/test_storage_mounts.py
--basetemp=.scratch/stg-003/executor-next/pytest-phases-all`.
It includes real local SQLite/process boundaries, not actual NFS. Exact1,332-input
suite source:
`8c41423c194e13f4c2739e8ed140f175ad81bebd941fbcc67fa415565ccc9e2d`.
The only subsequent source change corrected a stray word in the child-guard
module docstring; current before/after source is identically
`c3df372431ddaede5a23a70d9f8f8aaad17a7530548003b6d4218e44f4841873`.
Current Rootv16 and final lintc1b832/format0d1be8/types20011/docs60775 all joined0.
Types report0errors/37suppressed/93warnings; docs235human pages/35helpers and
format1318files. Earlier132/251/176 focused and2custody refusal tests passed;
counts overlap. `rtk git diff --check` passed. Exact commands/source comparison,
failures, document dispositions and limits are in
`.scratch/stg-003/executor-next/phases-integration.json` and current handoff.
Human provider/security/schema guidance and ADR175/177 changed together; INV025/
026 remain intact with no dependency, archive/public identity or concurrency
change. Home43GiB/root26GiB free and active suite187MiB were checked; owned Root
captures stay below2MiB and service memory128MiB.

Next qualify actual manager provenance/reference retention and immutable native/
rootless artifacts, compose broker/private SQL stopped custody, address unknown
pre-registration failures, journal ACK/retention, runtime/drain/restore and schema
activation. Both real NFS bindings, successful owned initialization/Ready/failure
drills, whole-stage migration/backup/restore/rollback/functionals and strict web/
build gate remain required. Source schema14/provider-unavailable remain and both
supplied shares are untouched. No STG003 acceptance/commit or later-task/production/
NAS/security/publication/deployment/schedule authority follows.

### Retained manager connection and serial broker checkpoint, 2026-11-16

Integrated only the reviewed two-new-file broker packet, fixed native ABI packet/
deadline follow-up and one-new-file bus lifecycle tests. Captured broker dependency
source hashes still match main; no stale whole snapshot was copied. The Root
serial actor retains actual journal/original lease/SDK ownership through native
outcomes and uncertainty. Qualified inventory, mounted quiescence, target drain
and compound SQL ACK remain unavailable; nonoriginal manager-bearing paths remain
held before effects. No native/JSON result advances the queue or releases custody.

The closed retained system/API-bus component authenticates PID1, connected EUID0
and unique owner, bounds authentication externally before method timeouts, and
retains exact references/jobs with permanent failed-epoch handling. ADR179 records
the existing host libsystemd/libc dependency under FW03/04; no Python package,
privileged HTTP process or execution concurrency was added. Updated human provider
guidance, INV026, ADR177 and ADR index together. References/jobs alone remain
insufficient manager/cgroup/kernel stopped proof.

Two actual owned ordering-reference experiments passed, including anchor-before-
creation. Protected Root busv1 failed closed on unavailable real-UID credentials;
its failed capture/exit1 remain retained. Corrected bus-authenticated EUID lookup
uses no racing proc augmentation. Fresh Rootv2 passed actual connection, fork and
real-disconnect refusals. Fresh Rootv3 passed same-connection atomic AddRef and
exact start/stop JobRemoved for one fixed `/usr/bin/true` UID/GID1000 service:
stopped loaded invocation persisted until explicit Unref, then collected. These
are actual manager/library checks, not approved mount, ManagerBusReference/SQL
capability, NFS or installed-profile qualification. All new owned units finished
not-found/inactive/dead/PIDs0/empty ControlGroup. Exact plans, preparers, commands,
Root source captures and outcomes are in `.scratch/stg-003/manager-reference/`
`bus-v1-receipt.json`, `bus-v2-receipt.json`, `bus-v3-receipt.json`,
`root-captures-post.json` and `manager-broker-integration.json`.

All-provider/mount suite passed1293cases310.36s(actual53120exit0):
`rtk proxy uv run --locked --extra server --extra mcp pytest
tests/unit/test_storage_provider*.py tests/unit/test_storage_mounts.py
--basetemp=.scratch/stg-003/manager-reference/pytest-all-provider-main`.
Exact1,339-input before/after source is unchanged:
`068616abfcc6513028210ed48f6df4ecb9de9cb1bbd8e2a91c0b101d866331c4`.
Initial whole-record comparison included capture timestamps; corrected input/
digest/head comparison passed. Project lint13109, formatbcdd13, types73101 and
docs91092 joined0:1325formattedfiles,0typeerrors/39suppressed/94warnings,
236humanpages/35helpers. Earlier99/137 focused cases overlap. Whitespace check
passed. Home43GiB/root26GiB free, owned pytest208,855,040B, three protected captures
each under1MiB and Rootservice128MiB/runtime30s. The integration receipt owns exact
commands, failed attempts, document dispositions and limits; handoff is current.

Next qualify actual helper containment and compose manager/broker custody. Primary
v257 review found ignored cgroup realization failures can leave a NULL path before
helper execution; prospective absent-before/empty-after paths alone are
insufficient. Strict missing-provenance holds remain. The concrete trace and safe
before-execution gate requirements are in
`.scratch/stg-003/manager-cgroup-witness/review.md`; no PID1 fault injection or
disappearance waiver was used. Qualified inventory/target drain/compound SQL
custody, pre-registration recovery, journal ACK/retention, runtime/restore/schema15
activation and immutable native/rootless profiles remain. Both real NFS exports
are untouched; actual binding/permissions/semantics/owned initialization/failures,
whole-stage migration/backup/restore/rollback/functionals and full strict gate
remain required. Schema14/provider-unavailable remain; STG003 is in_progress/
unaccepted with no commit, STG004–008 unstarted and stages4–5 draft. No production,
NAS configuration, deployment/publication/push or schedule authority follows.

### Positive privileged cohort and pin-survival checkpoint, 2026-11-16

ADR180 now amends175/177/178/179 and INV026: privileged helpers require a distinct
positively attached cohort and effect-worker original-pin survival. Existing host
helper capabilities and the unprivileged gate remain unchanged. Integrated only
the reviewed narrow parent/two-new-file helper packet
`e52556ab33095234045fe180bca712fd206316df066d8e5d6e721abbfd413952` after exact
baseline/dependency checks. Payload/helper roles share the actual parent slot and
finite name ledger. The new helper records exact pidfd/birth, host namespaces,
Root/CAP_SYS_ADMIN-only/NNP/filter/singleton geometry and inherited original OFD;
abort, actual join/empty/threads/removal and its distinct fence retain truthful
ownership. Partial registration or ambiguous FD close holds the slot without
retrying a reused numeric descriptor. Effect release remains unavailable until a
concrete captured-program capability proves the separate launch requirements.

Implemented the fixed syscall-worker filter and real local process tests. The
original slot cannot close/unlock/overwrite/become CLOEXEC; duplication is denied
to prevent a writable alias replacing a sealed output pipe. Readonly opens and
fixed-pipe writes, no shared mappings, benign memory advice, strict x86/x32,
exact mount safety flags14/unmount NOFOLLOW8 and default-denied exec/fork/threads/
network/namespace operations remain mandatory. TSYNC covers existing threads;
an offending-TID result is refusal. Independent review caught alias, thread-only
installation and unrestricted memory-advice gaps; all were corrected before the
final tests/Root probe. Final34 primitive cases pass on actual3.12/3.14, including
SIGKILL donor death with a live orphan retaining the original lock until its
actual subreaper join, and synchronized existing-thread close/unlock refusal.
First test command failed24setups on a missing basetemp parent; no primitive ran,
and failed logs are retained. Initial lint findings were corrected without waiver.

Actual protected Rootv17(a04a33exit0) passed helper/filter/pin/host namespace/
CAP_SYS_ADMIN-only attestation, live-fence and shared-slot refusal, unavailable
program grant, authority-hold abort and actual joined-empty-removed helper fence,
with the caller original lease still held. This used a fixed non-effect fixture
stage and nine Root-owned readonly captured sources; no mount/backend/program/
SQL/profile qualification follows. The owned unit finished not-found/inactive/
dead/PIDs0/empty ControlGroup. Exact sources, plan/preparer/command/result and
post-capture proof are in `.scratch/stg-003/helper-filter-next/`
`kernel-v17-receipt.json`, `kernel-v17-post.json` and `helper-integration.json`.

All-provider/mount suite passed1381cases314.14s(actual31218exit0) with the command
`rtk proxy uv run --locked --extra server --extra mcp pytest
tests/unit/test_storage_provider*.py tests/unit/test_storage_mounts.py
--basetemp=.scratch/stg-003/helper-filter-next/pytest-all`.
Exact1,344-input before/after suite source:
`5a235c025c55de83ad737bd0d47ef1b2d0181d0d8ed6e84752c0ec2d8f629fe2`.
Final source `b758e90ce048ff3ada46dc1ff238c4e2a091cc0db4752b2359ccb232b824ffe9`
differs only by ADR180 source/test hyperlinks, with final docs52584exit0. Lint73963,
types31890, docs96226 and format1a9241 joined0:0typeerrors/39suppressed/94warnings,
237humanpages/35helpers,1330formattedfiles. Focused148cases14076exit0 overlaps.
Whitespace check passed. Home43GiB/root26GiB free; suite208,916,480B and Root
non-effect unit128MiB/Tasks16/runtime30s. Human provider security, invariant and ADR
dispositions and all exact commands/failed attempts are in the integration receipt.

Bounded login-only DNS/export-advertisement checks resolved the authorized NAS to
192.168.10.4; `showmount -e` failed1 with RPC Program not registered. No NAS change
was made, and no client path or permission is inferred. NFSv4 does not need MOUNT
RPC, so actual qualified provider binding/access checks remain required rather
than requesting mountd. The exact filtered receipt is
`nas-export-prerequisites.json`. Neither test share has been mounted.

Next implement the exact captured helper program/sealed launch, qualified strict
NFS4.2 backend and protected target custody. Pure argument-builder research/source
is isolated; it grants no effects. Mounted/control/target drain, complete inventory,
compound SQL custody, pre-registration recovery, journal ACK/retention, runtime/
restore/schema15 activation and immutable native/rootless profiles remain. Actual
both-share NFS/failures and whole-stage migration/backup/restore/rollback/functionals/
strict web/build gate remain required. Schema14/provider-unavailable and STG003
in_progress/unaccepted remain; no commit, later task, production/NAS configuration,
host security/VM change, publication/deployment/push or schedule activation follows.

### Captured helper program, target and launch checkpoint

Integrated the closed NFS4.2/TCP/AUTH_SYS argument builder, protected helper
configuration/source approval, local managed mountpoint custody and private
launch1 codec. The builder requires explicit frozen `vers=4.2` and safety options;
it performs no DNS, syscall or option passthrough. Source approval captures the
actual protected config, stage and all eight helpers before any loan. Target
custody retains actual O_PATH/name/ancestry/mount facts at one derived empty
Root-owned local leaf; closing it neither removes the directory nor claims a
stopped executor. Codec data grants no execution or effect authority. The
standalone pre-effect guard is still being implemented in isolation.

Full provider/mount suite passed1583cases322.19s(actual61446exit0):
`rtk proxy uv run --locked --extra server --extra mcp pytest
tests/unit/test_storage_provider*.py tests/unit/test_storage_mounts.py
--basetemp=.scratch/stg-003/helper-program-next/pytest-all-main`.
Exact1,354-input before/after source was
`ba743dc5ad8e2085acd7d3bdc8020342d119ca9c7b133400a0b4a26e34f93cd3`.
Current source
`8911d51fdbaa32d2e58fe6506d12ce70eb3cad8eba4e8144906fb4ca92202084`
differs only by two private-golden links in `docs/schemas.md`. Whole-project
lint85294, format7ade2d, types10929, docs14179 and final docs42762 exited0:
0typeerrors/40suppressed/94warnings,1338formatted files and237human documents/
35helpers. Focused202cases8618exit0 overlaps the full suite. Exact commands,
packet hashes, checks, failed attempts and document dispositions are retained in
`.scratch/stg-003/helper-program-next/program-target-codec-integration.json`.

Actual owned Rootv19(c57a2bexit0) passed ten distinct readonly config/source
descriptor captures, protected local mountpoint custody, strict argument and
inert codec checks, authority-hold refusal and metadata-only closure while the
original caller lease stayed held. It launched no helper/effect process and used
no actual NFS. Rootv18(92240bexit1) refused the old fixture's missing explicit NFS
version; its failed intent and results remain retained. V19 used a fresh
controller/policy/spec and owned managed root, without retargeting accepted work.
Both owned units ended not-found/inactive/dead/PIDs0/empty ControlGroup; empty
owned mountpoint leaves remain. Exact captures, commands, receipts and post-checks
are alongside the integration receipt. Home42GiB/root26GiB free; this suite used
210,313,216 allocated bytes and each non-effect Root unit was bounded to128MiB,
16tasks and30seconds.

Human `storage-provider.md` now describes the strict NFS4 profile, requested versus
effective options and separate protected program/local-target custody.
`schemas.md` and two private goldens document helper-program1/helper-launch1;
existing archive formats and unprivileged launch2 remain unchanged. INV-026 and
ADR180 still require positive containment and original-lock survival before any
effect; no further invariant or decision change is needed for these non-effect
components. Initial native-message/golden and lint/type mistakes were corrected
and retained with their failed commands; final checks above passed.

Next complete the standalone pre-effect/abort guard and exact sealed retained
launcher, then qualify effect dispatch with fresh parent program/target/cohort
and complete inventory proof. Codec/config/readiness alone cannot open the gate.
Mounted/control/target drain, compound SQL custody, journal/recovery/runtime/
restore/schema15 and immutable native/rootless qualification remain unfinished.
Neither supplied NFS share has been mounted. Actual two-share success/failure,
whole-stage migration/backup/restore/rollback/functionals and the strict web/build
gate remain required. STG003 is in_progress/unaccepted; no commit, later task,
production/NAS configuration, host security/VM change, publication/deployment/push
or schedule activation follows.

### Standalone guard integration and failed actual Root probe

Integrated only the reviewed stage and new guard-test file from
`.scratch/stg-003/helper-stage-next/evidence/helper-stage-two-files.patch`
(SHA256 `1cf1b3c21df57b3c5f6298b0f00a027f527896b9960c1c1bf6563aa8bf46fb15`).
The original stage and35executable dependencies matched before application;
known human-contract drift was preserved. Public codec ASTs remain unchanged.
The stage prepares/aborts only; every effect byte and the helper release API
remain unavailable. Independent review corrected native framing and inherited
O_PATH flags before integration.

Main helper/NFS-argument component suite passed321cases11.01s(actual42900exit0):
`rtk proxy uv run --locked --extra server --extra mcp pytest
tests/unit/test_storage_provider_helper*.py
tests/unit/test_storage_provider_nfs4_arguments.py
--basetemp=.scratch/stg-003/helper-stage-probe-next/pytest-main`.
Ruffe13954, format47b297, types62009 and docs52897 exited0:
0typeerrors/40suppressed/94warnings,1339formatted files and237human documents/
35helpers. Exact before/after1,355-input source:
`5ae5cecbfb078e92fa67cf21d5b20e843417e8f6281c52f6d91f4eb293dd7336`.
These321cases overlap earlier component checks and do not replace a new complete
provider suite or strict package gate.

Actual owned Rootv20(76132exit1) failed before readiness: the production captured
child exited70 with no output, and neither planned case passed. No effect byte
was sent. Post-checks prove all13Root-owned captured sources unchanged, no mount
at the owned target, its empty leaf preserved and the fixture original root
absent. The exact own transient unit was terminal/PIDs0/emptyCG before its
metadata-only failed-state reset; final state is not-found/inactive/dead/PIDs0/
emptyCG. Service bounds128MiB/16tasks/30s held; actual29MiBpeak and1.132s.
No Root helper-program acceptance follows from the passing source tests.

`.scratch/stg-003/helper-stage-probe-next/guard-integration-v20.json` retains exact
commands, source/packet identities, actual failure and post-check evidence.
Human provider/schema contracts now distinguish prepared readiness from any
inventory/effect/Ready/SQL grant and specify unframed canonical message bytes.
INV026/ADR180 are preserved without relaxation. Diagnose the actual refusal
before a fresh captured probe. Typed prepared producer/executor and durable
complete-inventory components continue in isolated snapshots. Neither supplied
NFS share is mounted; schema14/provider-unavailable and STG003 unaccepted remain.

### Actual prepared-stage qualification and full component suite

Added only a closed fixed private `F` plus phase-byte diagnostic after actual
Root-owned nonblocking readiness-pipe qualification. Supplied paths/exception
text never appear; a phase byte `R` cannot be interpreted as prepared readiness.
The two-file diagnostic patch SHA256 is
`d22de4a6f90e44a794b63d7e7261f3de7792f6b6f345571db45fd1597b52a960`.
Exact245baseline/source files matched before integration; codec ASTs, guards and
effect refusal remain unchanged. Actual unprivileged3.12 script-FD probing ruled
out an extra interpreter descriptor; no unknown-descriptor allowance was added.

Actual Rootv21(582fe9exit1) reported `FN`, address/argument preparation, before
readiness. Its immutable fixture still approved `nas.example.test`; bounded
resolution under the fixed helper environment failed with errno-2. All13Root
captures/no-mount/empty-leaf checks passed and its exact owned terminal unit was
collected after metadata reset. V20 remains the earlier opaque failed attempt;
its precise phase is not retroactively asserted.

Fresh Rootv22(32765exit0) used a new fixture controller/policy/spec and the
authorized NAS with the supplied two candidate export strings, plus a common
`nas-lab-tank-test-shared` capacity domain. Actual production-stage `R`, host
namespace/cohort/CAP_SYS_ADMIN-only/filter/original-pin attestation, unavailable
grant, normal EOF and held-authority EOF, actual joined-empty-removed fences and
the caller original lock all passed. Source/target loans and descriptors were
actual; the selected15 marker remains an owned source fixture, not SQL or
installed-profile qualification. No effect byte, mount, sentinel initialization
or NFS data operation occurred. DNS preparation proves neither client export
syntax nor permissions/semantics. All13Root captures remained unchanged; final
unit state is not-found/inactive/dead/PIDs0/emptyCG, and its empty owned leaf is
preserved. Bounds128MiB/16tasks/30s held; actual29.3MiB and2.913s.

Full provider/mount suite passed1619cases361.84s(actual85534exit0):
`rtk proxy uv run --locked --extra server --extra mcp pytest
tests/unit/test_storage_provider*.py tests/unit/test_storage_mounts.py
--basetemp=.scratch/stg-003/helper-stage-probe-next/pytest-all`.
Exact1,355-input before/after source:
`2a6c11158610fb969370f81e66552a0314bed495f87a3c096264e2ef069d2d84`.
Focused326cases6305exit0 overlaps. Lint9b6b01, format1a9cff, types90823 and
docs47456 exited0:0typeerrors/40suppressed/94warnings,1339formatted files and
237human documents/35helpers. Whitespace check passed. Exact commands, patches,
Root plans/captures/failures/post-checks and document dispositions are in
`.scratch/stg-003/helper-stage-probe-next/diagnostic-root-integration.json`.

Next integrate the typed prepared producer/executor after the independent review
corrections, then qualify its actual Root orchestration. Durable SQL physical
identity/complete inventory and the effect-backend qualification path continue in
isolated source work. Complete inventory, program grants, mounted/target drain,
compound SQL acknowledgement, recovery/runtime/restore/schema15 and installed
profiles remain unfinished. Neither NFS export is mounted; all required actual
two-share, migration/backup/restore/rollback/functionals and strict gates remain.
STG003 is in_progress/unaccepted, and no later task or rollout authority follows.

### Prepared producer/executor source and actual Root orchestration

Integrated exactly four new files from V3
`.scratch/stg-003/helper-producer-next/evidence/helper-prepared-four-files.patch`
(SHA256 `6e4201169752a9e73ea07fff82f3fabc72eb41fa111bbfecc7ac45a113e93328`).
Twenty-five dependencies matched; the isolated old codec-only stage versus the
current protected diagnostic stage was explicit, with all three public codec
ASTs verified unchanged. Main validation and the Root probe used the current
stage. Added only the two new Root-module Python3.12 Ruff mappings. No new
dependency, private format or golden change follows.

Review corrected current prepared status after abort/clean exit, sticky `FR`
refusal parsing, and the attempted-name ledger ceiling when old payload files
were retired. The shared4096-name/empty-directory regression prevents creating a
new helper file/name after that ceiling. Earlier V1/V2 packets and failed test
attempts remain retained. The first Root verifier guessed a nonexistent manifest
filename and stopped before mutation; actual `manifest.json`/`dependencies.json`
were located and verified before application.

Main focused suite passed362cases17.46s(actual42668exit0):
`rtk proxy uv run --locked --extra server --extra mcp pytest
tests/unit/test_storage_provider_helper*.py
tests/unit/test_storage_provider_nfs4_arguments.py
--basetemp=.scratch/stg-003/helper-prepared-integration/pytest-main`.
Lint12071, format73128, types31104 and docs46935 exited0:
0typeerrors/40suppressed/94warnings,1343formatted files and237human documents/
35helpers. Exact1,359-input before/after source:
`3ebde0e51dc821902a67ffd72da7aa3f90647853bb4633837039a7c57b3b9c40`.
Earlier1619 full-provider results belong to2a6c1115, before these four new unwired
files and related config/docs, and are not claimed as a current full gate.

Actual Rootv23(54619exit0) passed the production typed producer/executor and stage
in both normal and held-authority cases. It proved actual sealed loans/input,
privileged preparation, overdue observation without cancellation, closed effect
grant, current readiness clearing, actual joined-empty-removed fence plus all
output EOF, component input closure and retained original caller lock. Two
immutable helper launch files and two exact native admissions remain; no native
terminal or SQL outcome was invented. All19Root captures were unchanged, the
owned target had no mount and remained empty, and the unit ended not-found/
inactive/dead/PIDs0/emptyCG. Bounds128MiB/16tasks/30s held; actual30MiB and3.634s.
The owned selected15 marker remains a source fixture, not real SQL/controller/
runtime or installed-profile qualification. No effect byte or NFS operation ran.

Exact commands, patch/source identities, test outcomes, Root captures/post-checks
and human-document dispositions are in
`.scratch/stg-003/helper-prepared-integration/integration.json`.
Human provider security and ADR180 now describe the producer's shared budgets,
retained executor/EOF/hold semantics and separate operation/SQL custody. INV026,
legacy launch2, helperlaunch1 and all consumer/archive identities remain intact.

Next review and integrate the isolated SQL identity/complete-inventory component
after its accepted-outcome freeze correction. The actual effect backend still
needs qualified context/bootstrap, mounted and target drain, compound native/SQL
acknowledgement, recovery/runtime/restore/schema15 and installed profiles. Actual
both-share binding/access/semantics/failure drills and all required migration/
backup/restore/rollback/functionals/strict gates remain unperformed. Neither
export has been mounted. STG003 stays in_progress/unaccepted with no commit or
later task activation; all rollout/production/publication limits remain.

### Current journal provenance and prepared-executor checkpoint

Late independent review found that helper input admission omitted the existing
payload producer's current journal epoch/PID-birth checks. V4 adds exact selected
epoch, current process/birth, boot and selection matching before any source loan,
pidfd allocation or publication. Five stale-record regressions refuse without
input files/names. Exact two-file patch SHA256:
`699fdd166fee8b82fb6a5982f9da6fd18eb780160575a2c6c464b53cb0a771dd`.
V3 bases matched before application; no codec/golden/effect-grant change follows.

Main367focused cases91698exit0(17.94s), lintd33d62, format312de3, types33430 and
docs85460 exited0. Source1,359 inputs was unchanged before/after:
`974331abee3f4a66071708bafd7b4bc452666baf41941e8758d82f8e4fe38f4c`.
Types0errors/40suppressed/94warnings,1343formatted files and237human documents/
35helpers. Exact current Rootv24(37432exit0) repeats the actual typed producer/
executor/stage normal/held EOF and fencing proof with current admission
provenance. All19captures, two retained inputs/admissions, no owned mount and
collected/PIDs0/emptyCG post-checks pass. Actual30.1MiB/2.920s stayed within
128MiB/16tasks/30s. No effect, SQL/native terminal or NFS operation ran.
Exact commands/results/limits are in
`.scratch/stg-003/helper-prepared-integration/provenance-integration-v24.json`.

The isolated SQL inventory candidate passed111cases and peer review, including
the accepted-completion-under-freeze correction; it remains unintegrated while
golden factories and human contracts are prepared. Backend design now identifies
a separate protected operator fixture-provisioning scope before SQL adopts a
genuinely new owned original archive. Root must review and explicitly amend the
ADR180 scope before implementing it; ordinary complete-inventory and unknown-
original rules stay unchanged. This is missing implementation, not a request for
authorization already granted for the two test exports. Actual mounts and all
remaining acceptance remain unperformed. STG003 stays in_progress/unaccepted.

### SQL inventory and protected fixture composition checkpoint

Integrated the reviewed SQL inventory nine-file packet
`.scratch/stg-003/provider-inventory-next/inventory-nine-files.patch`
(SHA256 `7c32de339c6a2533a3d929e5b8086fd5ee5cc85dda1441eb055602ee86c351d6`)
and separate two-file canonical fixture factory followup
(`b6c9d6e06c34b1b42df4722669e88eccc5b71688bd4f4c456dd750a1bc0ae5f4`).
Source dependencies matched before application; existing helper Python3.12
mappings were preserved. The accepted-completion-under-freeze correction is
included. Private identity/context data, append-only SQL history, complete
retained-owner CAS and reservation/restore validation are source components;
serialized evidence cannot construct live physical custody or Root publication.
Schema15 remains an unwired fragment and the normal runtime remains schema14
with provider capability unavailable.

The first broad main command was:
`rtk proxy uv run --locked --extra server --extra mcp pytest
tests/unit/test_storage_provider*.py tests/unit/test_storage_mounts.py
tests/unit/test_models.py
--basetemp=.scratch/stg-003/sql-inventory-integration/pytest-main`.
Actual38002 exited1:2failed/2040passed394.62s on unchanged1,366-input source
`7876423e42de79c876739e4335f2117d8ccfd45ff266784faed22b38bc2604c3`.
Both failures were obsolete hardcoded shared-budget fixture caps after private
identity/context reservation grew. The test caps now add that exact reservation
and retain the original tight contention margin; production limits are unchanged.
All9 shared-budget cases passed26.95s(actual65055exit0) using
`rtk proxy uv run --locked --extra server --extra mcp pytest
tests/unit/test_storage_provider_shared_budget.py
--basetemp=.scratch/stg-003/sql-inventory-integration/pytest-shared-budget`.
Earlier SQL-source lint/format/types/docs exited0; these are not a full gate.
Failed output and source-before/after identities remain retained.

ADR181 explicitly contracts the separate Root-local operator-fixture scope
before SQL adopts a genuinely new owned original. It grants no ordinary Library
unknown-original exception. Integrated protected plan/fixture lease V2, including
close poisoning/no descriptor-number retries, from the three-new-file packet
`5ade7bf2714ce75e946e31b1c5d09db3d16e0259330a247367899d24bc34e398`,
factory followup`d252b8471f4d6e4771c8e743073126b808e088fae12316d77bddc70ccc160864`
and reviewed V2 delta`276e8be9fc07207da2100c694bae7c299093bf5c5334c9747bac87e8eb3d99f3`.
Its isolated81 source cases/static checks passed; actual Root/effect qualification
of this new scope remains required. Ordinary application helper formats remain
unchanged.

Integrated exactly two new files from the fixed NFS syscall primitive packet
`456972f8fca9f01b94b18baa62278d832c01435446b596ae29f67703a735aa5e`
after four exact source dependency checks and explicit config/contract drift
review. Its isolated61 cases, actual Python3.12 import/compile and static checks
passed; no mount or libc effect ran. The primitive prepares fixed mount/ordinary
unmount arguments and reports raw return status only. Protected independently
approved OS-profile capture, actual filtered invocation, fixture effect grant,
mounted-resource custody and drain cannot be inferred from it.

Fresh broad main provider/mount/model checks under
`.scratch/stg-003/fixture-plan-syscall-integration/` passed2,184cases403.94s
(actual40565exit0) on unchanged1,371-input source
`4bfc2e1f42360c70b5720c1f58a085dd13b15bed1e0105d53949d2c40a83d08e`.
Lint84288, format34553 and docs60254 exited0;1352formatted files and238human
documents/35helpers. Whole types27694 exited1 with20test-only errors after
typed canonical factory integration. The narrow correction changes only the
fixture-plan test module: explicit mutable JSON typing, real stat_result fixture,
pipe narrowing, parameterized invalid indices and inherited-mutex fault injection.
All85focused cases passed2.99s(actual57075exit0), whole types30159/lint53de15/
format847797 exited0(0errors/40suppressed/94warnings), on unchanged source
`e0a48c68e842b97422b4e40f8e8639f33a06a478be2c326f55281e8675e56ec9`.
The full2,184 result belongs to4bfc2e1f; no full gate or new Root/NFS proof follows.
The prior actual Rootv24 prepared-only receipt belongs to974331ab, before these
new components. Shared physical cohort ownership, durable bounded fixture
journaling and closed preparation/result frames continue in isolated work;
no fixture executor/effect grant is activated.

Exact packet identities, commands, live sessions and remaining dependencies are
retained in `.scratch/stg-003/fixture-plan-syscall-integration/integration.json`
and `.scratch/stg-003/current-handoff.json`. Human contracts, INV026 and affected
ADRs now describe private history and pre-Library fixture authority separately.
Neither supplied export has been mounted; client path/binding/permissions and
required NFS semantics remain unverified. Actual effect/backend, compound
SQL/native custody, runtime/restore/profile checks, both-share failure drills,
migration/backup/restore/rollback/functionals and the strict final gate remain.
STG003 stays in_progress/unaccepted with no commit or later task activation.

### Shared physical custody and actual protected fixture cohort

Integrated the fixture journal primary/factory/V2 packets and shared cgroup
primary/V2/V3 packets sequentially after exact baseline/source dependency and
patch-hash checks. Integrated the inert prepared-address/outcome and copied
proc/mount metadata component with its separately rebased additive factories.
Exact packet/source identities, independent review receipts and all commands
are retained in `.scratch/stg-003/fixture-custody-integration/integration.json`.
No whole agent snapshot or copied configuration replaced main.

Review corrected physical pathname-generation resets, original PID checks before
shared mutex entry, finite known gate close draining, owned journal directory
walks and uncertain-number no-open holds. Preparation and dispatch now preserve
one canonical nonzero endpoint and evidence digest across retention, including
rehashed stored history. Admission uses the exact protected-plan binding grammar.
FENCED/TRANSFER facts remain inert; one unreconciled admission blocks another.
Existing helper source hashes changed and require fresh actual captures; ordinary
helperlaunch1/payloadlaunch2 and all publication identities remain unchanged.

First broad main60879 exited1:2309passed/26setup errors401.66s, plus one type
error13889, on unchanged1,383-input source
`a64272147c57ebe19ee84a4f1f549c96389c3cc6901c66bc0d6d11f8023d9992`.
All26 setup errors came from the older helper-manifest fixture assigning a
readonly shared-owner mutex. The correction changes only that test module to
allocate its explicit private unit owner, without a production fallback.
Fresh broad83453 exited0:2335passed396.85s:
`rtk proxy uv run --locked --extra server --extra mcp pytest
tests/unit/test_storage_provider*.py tests/unit/test_storage_mounts.py
tests/unit/test_models.py
--basetemp=.scratch/stg-003/fixture-custody-integration/pytest-corrected`.
Whole types56469/lint exited0(0errors/40suppressed/94warnings), preceding whole
format1360files/docs238human+35helpers and changed-test format check exited0.
Before/after source is unchanged:
`70d6f5054b1f0aef4894c9e7d8128a7cc302214e1cea28022781c2f158fdeae1`.
All failed attempts and the sole test delta are retained; no full gate follows.

Actual Rootv25(60315exit0) uses protected captured production plan/lease/journal/
fixture-cohort source in the dedicated owned system unit
`hfcache-storage-provider-test-2bbac82ba05e.service`. A real native admission and
original fixture OFD are held throughout both cases. Two fixture wrappers share
one physical owner and refuse overlapping work. Actual host namespace/singleton/
SYS_ADMIN-only capabilities/NNP/filter/pin attestation passes. Effect release
correctly refuses. Normal EOF exits0; changed-plan retained kill exits-9; both
require actual join/pidfd exit/hierarchical empty/exclusive original removal
before fencing and slot release. The caller's original lock remains excluded
until all owned references end.

Fresh Root post-checks prove all14captures unchanged, one immutable admission/
noevents retained, the dedicated managed base empty and no mount in self/PID1
tables. The original fixturelock is obtainable after all fences. The owned unit
is not-found/inactive/dead, MainPID0/ControlPID0/empty ControlGroup. Actual2.558s/
29.1MiB stayed within30s/128MiB/16tasks. Capture bytes276276; local free space
home41GiB/root26GiB. No NFS bytes were written or cleaned. Root fixtures remain
preserved at `/var/tmp/hfcache-stage3-fixture-2bbac82ba05e` and the corresponding
owned `/run/hfcache-stage3-fixture-2bbac82ba05e/managed`.

The v25 plan pins explicit component-only source approval; the fixed fixture
program profile is absent. This proves no source-qualified effect grant, SQL/
controller/runtime/schema15, initialized archive, live mounted-resource custody,
NFS binding/permissions/semantics, installed OS closure or ordinary Library+
fixture co-residence. The candidate export strings remain unverified. No mount
or effect byte was emitted. Human schemas/provider security, INV026 and ADR181
now describe these private data/lifetime boundaries and preserve all originals.

Next review/integrate isolated protected fixture programV2 with all17 plan/config/
stage/helper descriptor loans, local target and standalone guarded fixture stage.
Actual producer/executor/grant, durable mounted-root handoff and qualified ordinary
drain/unmount must exist before any NFS effect. Ordinary SQL/context/wire/ACK,
runtime/restore/profile and both-share/full acceptance remain required. STG003
stays in_progress/unaccepted; STG004–008 remain ineligible, stages4–5 draft and
all production/NAS/security/publication/deployment/schedule limits unchanged.

### Protected program source loans and actual local target

Integrated exactly the local target two-new-file packet
`e06a60323e4110be0720bd1ec24c4b1a28d2965db05e8b7ddcff4ef80b2032ff`
after all11runtime dependencies matched, including actual Main journalV2.
Independent33-case review and Root full-source review found no additional
blocker. Actual local leaf ownership remains separate from mounted-root custody.

Integrated program primary/factory/V2/V3 packets sequentially after exact source,
lock, golden and factory baseline checks. V2 adds the actual captured plan FD to
the same loan; V3 closes three independently found lifetime defects: a rejected
nested borrow preserves its outer17FDs/flag; an initial unqualified fstat slot
is retained without a numeric close; repeated unknown close remains unhealthy
with the exact retained owner. All frozen earlier packets and failed attempts
remain. Final runtime source65a24ab6, canonical factory4d69bd96 and all four
packet hashes are recorded in
`.scratch/stg-003/fixture-program-target-integration/integration.json`.
No whole snapshot, runtime dependency, ordinary bootstrap or Library exception
was introduced. Added exact Python3.12 mappings and human schema/provider/ADR181
source/test/golden boundaries in the same package.

Main target265cases11.82s(66265exit0) and whole static/docs checks passed on
unchanged1,385-inputcc64a51a. Expanded program/fixture/model631cases18.15s
(48989exit0) passed using
`rtk proxy uv run --locked --extra server --extra mcp pytest
tests/unit/test_storage_provider_fixture*.py tests/unit/test_models.py
--basetemp=.scratch/stg-003/fixture-program-target-integration/pytest-program`.
Whole lint71977, format76949, types15465 and docs11831 exited0:
1364formattedfiles,0errors/40suppressed/94warnings and238human documents/35helpers.
Before/after source is unchanged:
`4574dccbf37244180f3764bd7e9a6b39732e7150653b3a2da5c57aefab405327`.
Earlier2335broad results belong to70d6f505; these related checks are not a new
full gate after five new unwired program/target files and associated config/docs.

Actual Rootv26(37561exit0) uses21captured Root TCB/driver files and a real
protected profile/plan, lease, native admission and local target. All17readonly
plan/profile/stage/helper FDs are actual and unique; kernel write refusal and
nested borrow preserving outer custody pass. Actual target creation, local
underlay facts/loan/postcheck and FD-only held close pass. Both actual shared
fixture-cohort normalEOF and changed-plan kill cases repeat privileged
attestation, unavailable effect release, actual join/pidfd exit/hierarchical
empty/exclusive removal/fence and caller original-lock exclusion.

Fresh post-checks prove all21TCB/driver captures and the profile/fifteen source
copies unchanged. One empty owned local `binding-0` leaf remains; self/PID1 mount
tables contain no owned mount. Native admission/noevents remains, and the
original fixturelock is obtainable after all references end. The dedicated
`hfcache-storage-provider-test-e56e1df00f97.service` is not-found/inactive/dead,
PIDs0/emptyCG. Actual7.067s/30.9MiB stayed within30s/128MiB/16tasks; captured
inputs381876bytes plus bounded copies remain below2MiB. Preserve the owned
`/var/tmp/hfcache-stage3-fixture-e56e1df00f97` and matching `/run` fixture.

The profile's stage is captured kernel-component test source. It is not the new
fixed fixture launch/effect stage; this qualifies source/underlay mechanics,
not semantic program/OS closure, NFS, SQL/controller/runtime/rootless or ordinary
Library co-residence. No effect byte, mount or NFS write occurred. Exact Root
prepare/run/post commands, plan digest, sources, limits and final unit state
are in the integration receipt. Actual proc mounted-root handoff is unproved.

Next implement the real manifest/executor and concrete prospective/captured/
drained resource owner against the fixed fixture stage. The ordering/hook design
is `.scratch/stg-003/fixture-program-target-integration/executor-design.md`;
no data-only grant/resource or arbitrary command/path is allowed. Actual ordinary
drain/unmount must be qualified before releasing a test-export mount. All
ordinary SQL/context/wire/ACK/runtime/restore/profile, both-share NFS/failure and
required functional/full gates remain. STG003 stays in_progress/unaccepted,
STG004–008 ineligible and stages4–5 draft, with all scope boundaries preserved.

### Fixed fixture stage source and actual guarded preparation

Integrated exactly three new stage/test/private-golden files and the separate
append-only canonical factory. Stage packet SHA256
`9252bfef8d21291d3e2df1050acbb60b62a59809c5d2173006b8da914d095ff4`,
factory`ff003281c7098c08664702f269c3df375133716f32a1379ad40acbdd8e853315`,
runtime8e0aa9a7, golden8d3280c2 and factory372eeabc. All17actual runtime
dependencies matched. Root full-source and independent narrow review closed
basename projection, inclusive remaining-byte budget, output FD ordering,
mountID-before-directory-getattr and implicit x86_64 listing LARGEFILEbit gaps.
No dependency, ordinary helper/payload format, Library exemption or new Root
route is introduced. Added exact Python3.12 maps and maintained schema/provider/
ADR181 links/semantics in the same package.

Main full provider/mount/model suite20078 exited0:2483passed410.99s:
`rtk proxy uv run --locked --extra server --extra mcp pytest
tests/unit/test_storage_provider*.py tests/unit/test_storage_mounts.py
tests/unit/test_models.py
--basetemp=.scratch/stg-003/fixture-stage-integration/pytest-main`.
Lint73158, format58748, types85525 and docs76674 exited0:1366formattedfiles,
0errors/40suppressed/94warnings,238human documents/35helpers. Before/after
1,391-input source is unchanged:
`170eef08c44497ce5ca8496eac7fdbdc7667f6d90100459e9a0b70bf9aeb1ec3`.
This is a broad component regression, not the required final strict gate.

Actual Rootv27(74633exit0) executes the real fixed fixture stage from its actual
inherited protected descriptor with17source inputs, full accepted admission,
actual local target, donor pidfd/original fixture pin and actual gated cohort.
Protected source/host/target guards, approved-server IPv4192.168.10.4 preparation,
fixed libc/argument preparation, privilege drop/filter/census and pin attestation
pass. One exact scoped prepared-address frame plus R is observed. An overdue
observation leaves the child alive; H release remains unavailable. Changing the
owned plan then closing the effect writer yields actual EOF exit0, actual
join/pidfd exit/hierarchical empty/original leaf removal/fence, with caller
original exclusion retained until all references close.

Complete fresh postchecks prove21RootTCB/driver captures, actual profile/fifteen
source copies and exact sealed launch unchanged. The dedicated empty owned
local leaf is preserved, with no mount in self/PID1 tables. One native admission/
noevents is retained, originalfixturelock is obtainable after all fences, and
`hfcache-storage-provider-test-358cd8d491ef.service` is not-found/inactive/dead,
PIDs0/emptyCG. Actual5.477s/34.8M stayed within30s/128M/16tasks;424179captured
inputbytes plus bounded copies remain below2MiB. Preserve the owned
`/var/tmp/hfcache-stage3-fixture-358cd8d491ef` and corresponding `/run` fixture.
No effect byte, mount syscall, ACK, mounted-root handoff, NFS, SQL/controller/
runtime/rootless or full installed OS closure acceptance follows from PREPARED.
The exact commands, plan, source/frame hashes, postchecks and limits are in
`.scratch/stg-003/fixture-stage-integration/integration.json`.

After the unchanged full-test capture, only three human contracts changed to
specify launch2 ordinary drained unmount and bounded cleanup. Current source
`0672cf7fd297f84adacbc2748cec5e67bec8776342c0671fbf6dfc22338d292f`
passes docs39652(238/35). Actual one-use cleanup claim, retained underlay/current
approved source, initial+two cleanup cap, real-path NOFOLLOW8 and unconditional
postresult HOLD/actual kill+fence+EOF/independent durable absence are required.
This is contract direction, not implemented unmount acceptance. Existing V1
golden/factory/behavior remain unchanged; a minimal existing AST-test update is
explicitly authorized to remove its obsolete global prepare_unmount prohibition
while adding exact version2-gated behavior tests. No getattr dodge or waived
fork/exec/system restriction is allowed.

Real SDK/source-input budgeting, actual early Popen/pidfd/birth retention before
postchecks, strict current-ready state, prospective/captured/drained resource,
typed gate/cleanup/underlay and actual absence bridge remain in progress.
Ordinary unmount must qualify before any authorized test-export H. Both exports
remain unmounted; all ordinary SQL/context/wire/ACK/runtime/restore/profile,
actual NFS/failure/functional/migration/backup/restore/rollback/full gates remain.
STG003 remains in_progress/unaccepted with no commit or later-task activation;
stages4–5 remain draft and all production/NAS/security/publication limits hold.

### Guarded fixture unmount source integration

Launch2 is integrated after exact dependency/baseline/packet verification and
Root review of the complete runtime delta and tests. Frozen1,393-input source
`b1f85ace80afd65beafd7cad688029a1310f94e6285e6770a725f79317196d50`
passed1,142 fixture/helper/filter/NFS-primitive/mount/model cases22.07s and whole
lint/format/types/docs (1,367 formatted files,0type errors/40suppressed/94warnings,
238human documents/35helpers). Before/after source identities agree. Commands,
actual joined exits, exact five-file packet hashes and limitations are retained
in `.scratch/stg-003/fixture-unmount-integration/integration.json`; current
interruption handoff references that receipt. Earlier2,483-case results and
actualRootv27 preparation remain bound to their earlier170eef08 source.

The fifteen-key launch2 adds a closed six-field cleanup projection and exact
execution suffix. Child entry retains the original local underlay and ancestor
checks, observes exact host/self NFS binding without covered-leaf access or DNS,
prepares one derived real-path ordinary unmount, and always holds after its raw
result. Actual kill/fence/outputEOF and independently persisted absence still
precede resource-pin release. Original launch1 golden/factory bytes remain
unchanged; only the explicitly approved obsolete global AST unmount prohibition
was removed, with fork/exec/system restrictions preserved and phase checks added.
This source integration grants no parent H, drained ticket, cleanup claim or
absence. A future actual mount must already freeze this unmount-capable stage
and profile; accepted work must never be upgraded or retargeted for cleanup.

Actual manifest/executor/resource integration continues in isolation. Review
identified initial-fstat ownership ambiguity that must deny fresh proc opens,
and a ticket-only underlay loan that must instead join the actual one-use cleanup
claim/execution and monotonic three-helper budget. Both are being corrected
before integration; source-local results do not qualify actual Root or NFS.
Neither supplied export is mounted; schema14/provider unavailable, migration15
unwired and STG003 in_progress/unaccepted remain. Later tasks are ineligible,
stages4–5 draft, and production/NAS/security/publication boundaries are unchanged.

### Actual fixture SDK and prospective resource qualification

Launch3 source is integrated after exact23dependency/packet checks and complete
Root review, preserving launch1/2 golden/factory bytes. Its explicit reconciled
kind, custody digest and null root represent no fabricated capture. The source
checkpoint passed1,185 related cases21.95s plus whole static/docs on unchanged
1,395-input8e32b383. Exact commands/actual exits/packet hashes and the initially
wrong factory-locator attempts are preserved in
`.scratch/stg-003/fixture-stage-reconcile-integration/integration.json`.

The real input producer/executor, separate prospective/captured/drained resource
and narrow retain_gated hook are now integrated after exact packet/baseline/
posthash checks. Resource dependencies were explicitly rebased to the frozen
SDK/manifest/cohort and Mainstage3;43resource/147related checks passed before
integration. Root review corrected initial-fstat/opaque/unqualified ownership
before fresh allocations and strict current readiness, preserving historical
PREPARED data. The actual child/pidfd/birth is retained before source/target
postchecks and attachment. No parent H is enabled by this base.

Unchanged1,403-input source
`9fb45f50fd5e01c5c2629909e0109aa24862b14e14d98a0d9b1b924496d3e6ee`
passes2,648 provider/mount/model cases413.58s (actual22326exit0), whole lint,
format(1,375files), types(0errors/40suppressed/95warnings) and docs(238human/
35helpers). New Root modules and affected tests retain explicit Python3.12
formatting targets. Capture/reconciliation/launch3 contracts, INV026 and ADR181
were updated in the same package; actual SDK/source/custody links and private
golden factories are documented. Human registration remains separate from
provider effects; no new public transport or MCP tool is introduced.

ActualRootv28 uses fresh owned plan
`.scratch/stg-003/fixture-executor-integration/kernel-plan-v28.json` (6d96fb7e),
unit `hfcache-storage-provider-test-f54a33b425d7.service`, and derived custody
`/var/tmp/hfcache-stage3-fixture-f54a33b425d7`. The real SDK and captured stage
reach PREPARED at192.168.10.4; overdue observation remains live/prepared. Actual
prospective resource registration precedes its independent original-OFD pin and
local underlay dup. Deliberately changing the owned plan clears current prepared;
EOF abort exits0, actual wait/pidfdexit/empty original cohort removal and both
output EOFs precede resource cancellation. All known prospective FDs close while
the caller's original lock remains held. The unit then exits successfully,
10.928s/37.2MiB, and is collected withPIDs0/emptyCG. Complete postchecks prove
all25TCB captures, profile/15sources and2sealed inputs unchanged,4journal records,
no owned mount and final lock release. Postchecks use capped full kernel mount
tables before owned-file reads and never inspect the managed leaf; no physical
post-run emptiness claim is made. Root fixture captures remain under2MiB and
the complete Main pytest fixture occupies229MiB; no NFS bytes were written.

Exact commands, packet/factory/dependency/source identities, all actual terminal
exits, independent review corrections and limits are retained in
`.scratch/stg-003/fixture-executor-integration/integration.json` and current
interruption handoff. The deliberately invalidated plan is retained evidence,
never a new-work fixture. The first actual H must use fresh qualified final
source/profile and completed cleanup/reconciliation authority.

This proves actual SDK preparation/local prospective custody/held-plan EOF/
fence/cancel only. It does not prove H, ACK, NFS root capture, ordinary drained
unmount, independent absence, SQL/runtime/schema15 or full installed OS closure.
Actual cleanup claims, the shared three-helper budget, claim-bound underlay,
uncaptured reconciliation and durable absence continue in isolation. Both test
exports remain unmounted and client syntax/permissions/bindings/sentinel/
semantics/failure checks remain unverified. STG003 is in_progress/unaccepted;
schema14/provider unavailable, later tasks ineligible and stages4–5 draft remain.
No production/NAS/security/VM/publication/deployment/schedule boundary changed.

### Durable cleanup contracts and pre-effect fault review

The maintained schemas now specify distinct drain1, terminal absence1 and
helper-fence1 records, with actual-owner construction/publication order and
pre-effect byte/file reservations. Logical `max_attempts` retains its existing
admission meaning; cleanup helpers keep their separate three-helper, journal
step/event and input budgets. Docs238human/35helpers pass on1,403-inputbe3946ea;
only contracts changed after the previously tested9fb45f50 runtime. No new
record data grants drain, stop, cleanup or release authority.

The isolated SDK cleanup/fence/budget packet is frozen at executor eb846292,
manifest edfa21e2 and fixture cohort65b9b423, with101focused source/local cases
7.20s plus owned static/actual3.12 import checks. Root preflight verified exact
Main baselines, all eight candidate files, three packets/factory and support
dependencies. Companion resource70d012eb joint freeze/actual-guard tests remain
pending. These packets are not Main runtime acceptance. Review corrected
projection access during exclusive underlay borrowing, lost partial mount IDs,
future-budget double charging and missing durable protocol-failure retention.
A reported retirement-postcondition blocker was retracted after checking exact
70d `_sdk_known`: known retired/cancelled owners are permitted only with all
owned FDs closed. No code or effect was changed based on that stale assumption.

A separate actual unprivileged fault injection reproduced initial-fstat cleanup
closing a reused descriptor in fixture `_open_control`; the same generic cold
`_at`/`_directory` pattern is under focused review. The original proof and failed
import attempt are retained in the SDK cleanup lane. A narrow custody fix and
actual descriptor-reuse regressions are required before H; uncertainty must
retain the real owner and deny fresh opens, never retry an unqualified number.
Fresh v29 NoH SDK/FENCED-receipt scripts are prepared and syntax3.12 checked
only; they have not been captured or executed. Current checkpoint/followups are
in `.scratch/stg-003/fixture-cleanup-integration/current-integration-handoff.json`.

Same-plan logical-admission completion still requires an actual final-owner
capability; history/FENCED/apparent absence or a new plan cannot bypass unknown
ownership. The later fixture payload must use distinct real fixture adapters,
qualified immutable service application artifacts and actual resource loans/
fences. Existing transactional initialization requires a real archive mountpoint:
create child as service, fence creator, drain/unmount control, mount the derived
child, then initialize unchanged and validate separately. No fake mount table,
ordinary bootstrap/inventory or Root application import is authorized.

Main H remains unavailable; neither supplied export is mounted. Actual NFS,
ordinary SQL/context/runtime/schema15/restore/profiles, functionals and the final
gate remain required. STG003 is in_progress/unaccepted, later tasks ineligible,
stages4–5 draft, and all production/NAS/security/publication boundaries unchanged.

### Integrated cleanup custody and actual native fence checkpoint

The frozen SDK/manifest/resource cleanup packet and separate direct cleanup
lock-order and initial-fstat descriptor-custody fixes are integrated after exact
baseline/dependency/packet/posthash checks. Executor eb846292, manifest edfa21e2,
resource c200cec6, generic cohort7e518706 and fixture cohort85080e8b preserve
explicit H refusal. Actual executor mutex precedes the physical mutex even for
direct cleanup calls. Every newly allocated metadata descriptor is registered
before its first fstat; unknown custody retains the real owner and denies fresh
work, while known siblings drain without closing a reused unqualified number.
Four actual Python3.12 FD-reuse fault routes reproduce the old defects and pass
the repair. Durable fence/drain/reconciliation/absence records remain observations
of actual owners, never constructors of process or resource authority.

Unchanged1,412-input source
`70622ccd42b65d5f94459642d875cc76029272ff32539b7b8db7159588f6e7e6`
passes2,787 provider/mount/model cases419.50s (actual13760exit0), whole lint,
format(1,380files), types(0errors/40suppressed/99warnings) and docs(238human/
35helpers). Earlier paired1,055cases24.46s remain separately bound to083e75e9;
they are not additional distinct cases. The subsequent three human-contract
changes give540eefbe, with documentation alignment passing actual2634exit0;
no runtime code changed after the2,787-case run.

Fresh actualRootv29 uses owned plan
`.scratch/stg-003/fixture-cleanup-integration/kernel-plan-v29.json` (4a20a135),
unit `hfcache-storage-provider-test-1205bac8ca48.service` and derived custody
`/var/tmp/hfcache-stage3-fixture-1205bac8ca48`. The real SDK/fixed stage reaches
PREPARED at192.168.10.4; overdue observation remains live/prepared. Actual
prospective resource pin/underlay custody precedes deliberate owned-plan
invalidation. Held-plan EOF exits0; actual wait/pidfdexit, both output EOFs and
empty original cohort removal precede immutable helper-fence1 and once-only
native FENCED publication. Known prospective FDs then close while the caller's
original fixture lease remains held. Complete postchecks preserve25TCB captures,
profile/15sources/3sealed inputs and5journal records, prove no owned mount and
final original-lock release, and confirm the successful unit is collected with
PIDs0/emptyCG. Capped full mount tables precede owned-file reads; the managed
leaf is never accessed. Captures/profile occupy under2MiB, actual13.588s/41.6MiB;
the Main pytest fixture is230MiB, with root26GiB/home40GiB available. No NFS bytes
were written. RuntimeMaxSec30 belongs only to this no-effect component test and
does not assert cancellation of hard-mounted NFS I/O. The deliberately invalidated
plan remains evidence and must never be reused for new work.

Exact commands, tested sources, narrow packet hashes, actual terminal exits,
review corrections, failed attempts and limits are retained in
`.scratch/stg-003/fixture-cleanup-integration/integration.json` and the current
interruption handoff. Review retracted a stale retirement-postcondition concern
after reading the exact `_sdk_known`; no change followed that false alarm.
Known unchanged bound mounts currently poison absence observation in c200cec6;
the reviewed contract now requires a normal-guard None result, retained healthy
pin/ticket and a fresh bounded cleanup claim. Its separate fix and actual H
release remain the next narrow changes. Same-plan logical completion requires
an actual native completed-owner registry, never parsed history or a replacement
plan. The relevant schemas, storage-provider guide and ADR181 record these
contracts before implementation.

This checkpoint qualifies no H, ACK, NFS-root capture, actual drained unmount or
independent absence, SQL/context/runtime/schema15, immutable application artifact
or complete installed OS profile. Both approved test exports remain unmounted;
client syntax/bindings, permissions, sentinel and hardlink/rename/failure testing
remain required. The distinct unprivileged fixture payload/real child mount/
unchanged initializer, normal provider wiring, restoration, functional surfaces
and final gate remain. STG003 is in_progress/unaccepted, later tasks ineligible
and stages4–5 draft. Production/NAS/security/VM/publication/deployment/schedules
remain unchanged.

### Known-bound cleanup retry correction

The separate two-file5eb66883 patch is integrated exactly: resource1cd08181
and testb6ff2786. An unchanged verified bound mount returns None inside normal
actual SDK guard exits, publishes no absence, retains healthy original pin/ticket
and permits only the next fresh monotonic cleanup claim. Changed, moved, alias
or unknown ownership still refuses. Independent review confirms the older65b
cohort dependency remains compatible with Main85080's separately reviewed
lock-order/first-fstat fixes; no fence/ticket ABI was substituted.

Unchanged1,412-inputb7cf3186 passes153 focused resource/executor/lock/custody
cases3.60s (actual21413exit0), affected lint/format/types and docs238human/35helpers
(actual98313exit0). Exact source captures, commands, packet/posthashes and the
first receipt-comparison failure are in
`.scratch/stg-003/fixture-cleanup-integration/known-bound-retry-integration.json`.
That failed comparison included capture timestamps; exact source identity,
files and Git head matched before/after. The full2,787 result remains bound to
70622, and actualRootv29 remains no-H evidence for that earlier source.

ADR181 and the provider guide now explicitly require genuine child remount
before the unchanged initializer, distinct live creation custody, an immutable
nonroot application artifact, original-pin protection through the initial exec
and full pipeline reservations. Those later two contract edits give546677a7;
docs238/35 pass actual94883exit0. They introduce no executable payload or new
format. The control-helper loop and full create/init/validate pipeline remain
separate qualification scopes. Main H remains refused; neither approved export
is mounted, STG003 is unaccepted and all later-task/production boundaries hold.

### One-shot fixture dispatch source integration

The three-runtime22556dc4, two-new-test8b104dac and three-compatibility-test
e51ec495 packets are integrated exactly after all baseline/dependency/packet
checks, narrow dry applications and eight posthash matches. Executor5178e5ca,
manifest3673f883 and fixture cohort5b3af50e now join current actual preparation,
original lease, resource or consumed cleanup claim, source reservation and
process/cohort/filter identity before durable endpoint-bound DISPATCHING. The
actual accepted private dispatch and attempted state precede the single H+EOF;
write/close ambiguity retains that same dispatch and replay refuses. Direct
entry keeps executor-before-physical lock ordering. Both pipe allocations are
pending before first fstat; unknown slots quarantine without numeric close,
while known sibling cleanup remains finite even after another close fails.
No post-H validation traverses the possibly covered target.

Unchanged1,414-input
`974a4816c1667aac5eecb43777278d97b6de50dd72b536a00df06197bb001add`
passes706fixture/cgroup cases23.50s (actual96533exit0), whole lint,
format1,382files(actual96699exit0), types0errors/40suppressed/99warnings
(actual54705exit0), docs238human/35helpers(actual1075exit0) and actual3.12
stdlib runtime import/changed-source compilation. Isolated208joint cases9.13s
and13new real local process/FIFO/FD-reuse/flock vectors remain separate source
evidence; independent broker13cases0.50s and Root full runtime/compatibility
diff review found no remaining concrete blocker. Compatibility edits explicitly
substitute Root FIFO ownership only in private unit fixtures, supply native
program custody fields and replace an untyped resource fixture with its concrete
type. Release without the actual dispatch remains refused. No runtime bypass,
new durable format, dependency or execution-concurrency change was introduced.
Maintained provider/ADR181 contracts describe the one-shot boundary in this
same package. Exact commands, hashes, checks and failed attempts are in
`.scratch/stg-003/fixture-dispatch-integration/integration.json` and current
interruption handoff.

This is executable source capability, not installed Root/NFS qualification.
The earlier full2,787/actualRootv29 remain bound to70622; v29's explicit
refusal-stub AST guard prevents accidental reuse with this H-capable SDK.
Native same-plan final-owner completion and both historical-budget consumers,
fresh immutable Root captures/profile and persistent no-timeout-as-stop
controller still require qualification before the actual two-export control
loop. No NFS share has been mounted. The unprivileged candidate application
artifact builds/relocates/imports in248,078,256bytes/6,449files within its planned
256MiB/8,192-name ceiling, with26locked dependencies and all260wheel Python
files matching its earlier Main source. It is still user-owned and proves no
immutable artifact, payload, filter or NFS semantics. Its exact commands,
inventories and failed diagnostic entry-path attempt are retained in
`.scratch/stg-003/fixture-payload-artifact-next/integration.json`; a final
payload needs rebuilt source and protected profile qualification.

Ordinary provider SQL/context/wire/custody/runtime/schema15, child creation/
initialization/semantics, restore/profiles, functional surfaces and final gates
remain required. STG003 stays in_progress/unaccepted, later tasks ineligible,
stages4–5 draft and production/NAS/security/VM/publication boundaries unchanged.

### Native completion integration and first actual NFS failure

Completion packetdc340052 is integrated exactly after eight baseline/posthash
and nine dependency checks, Root runtime/compatibility review and independent
20case3.72s native-process/FD/journal review. Journal0269f09c, SDK1b4f2338 and
producer26486940 preserve existing H ASTs. Actual successful final closure alone
mints the native completed owner; historical bytes/files remain charged, both
producer budget paths use the native count, old tokens survive2→3 admissions
and old work refuses. Unchanged1,415-inputa160541f passes726fixture/cgroup cases
25.45s(actual76292exit0), whole lint/format1,383/types0errors40suppressed99warnings/
docs238human35helpers and actual3.12 stdlib import/compile. Exact frozen candidate
279cases10.88s remain separate. No Root/NFS success follows from those tests.

The fresh control drill's proposal is
`.scratch/stg-003/fixture-control-nfs-next/capture-plan.json`, SHA42e7efbb,
plan3ed0d2119f8f. Root fixture capture exited0 with25TCB/runner inputs662,892B
and profile copies352,827B; planned peak7,159,815B/314files fits16MiB/1,024.
Host is hfcachewriter.lab.cross.solutions, kernel6.12.0-254.el10.x86_64,
SELinux Enforcing. Only passive kernel metadata identified the production
mount; no production data was read. The owned unit
`hfcache-storage-provider-test-3ed0d2119f8f.service` uses no runtime/stop/watchdog
kill deadline, SendSIGKILL=no, NNP,128MiB/16tasks. Its captured controller
independently checked effective own-unit properties before entering the fixture
lease. The actual command is still running as session45592; it has no terminal
exit or passing result.

The actual first mount succeeded and capture/A, exit0, native helper fence and
durable drain completed. Client binding is exactly
`nas.lab.cross.solutions:/mnt/tank/huggingface-archive-test-1`, endpoint192.168.10.4,
derived `/run/hfcache-stage3-fixture-3ed0d2119f8f/managed/binding-0`, mount850,
device0:114/root inode34, NFS4.2/hard/tcp/sec=sys/rw/nosuid/nodev/noexec. Effective
nconnect4 is observed; separate physical capacity is not inferred. The local
underlay is mount45/inode22763. Write permissions, sentinel and hardlink/rename
semantics were not tested. No payload, sentinel, child or archive was written.

The controller307744/birth112986399 is LIVE/HOLD at
`held:prepare-cleanup-observe`. The immutable journal has seven events, ending
at cleanup PLANNED step2; one cleanup launch exists, no cleanup ATTACHED/PREPARED/
H/outcome or child exists, and its prepared cohort is actually empty. Only the
metadata controller remains in the broker subgroup. Source review found the
actual cleanup-loan context sets underlay_borrowed before SDK._fresh_metadata;
the new H guard's generic resource health refuses that legitimate loan before
Popen. The exception poisons retained resource/partial execution custody, so a
source patch cannot heal this live actor. Mount850 remains present. A diagnostic
single os.read initially truncated proc mountinfo and returned no matching row;
that is not absence evidence. A subsequent complete read confirmed850 and its
capture/drain records. All failed observations are retained.

The old captured controller has no resume channel. No generic unmount, debugger
injection, fake old admission/fence/ticket/completion, lock replacement or new
plan bypass is authorized. ADR181 and the provider guide now specify distinct
protected native recovery: independently qualified old process/cohorts, actual
metadata-subgroup freeze, SAME original OFD transfer, genuine local underlay,
no owned NFS references, a separate recovery-exclusive pin, same physical parent,
one-shot constrained ordinary unmount, real new-helper fence/EOF and durable
independent absence before old-controller retirement. The actual Root
pidfd_getfd prerequisite succeeded on the unchanged original flock inode135415952/
device64768; only the probe's duplicate closed, and the original owner stays
live. No freeze, stop or recovery unmount has occurred. Recovery implementation
and dual-pin tests are in isolated work; missing machinery is not a permission
request or a reason to weaken security. The failed original plan/history stays
preserved and must receive a distinct genuine terminal recovery disposition
before a fresh two-export run.

Current exact command/plan/script/source and held-state evidence is under
`.scratch/stg-003/fixture-control-nfs-next/`, including
`held-diagnostic-1.json` and `pidfd-transfer-prerequisite.json`; the external
handoff's `active_control_nfs` owns live session/unit/PID/path restrictions.
Normal cleanup's exact-claim/execution/active-loan health correction is being
tested in Main; it does not change the captured live source. The second export,
two-target provider/SQL/API acceptance and final gates remain unperformed.
STG003 remains in_progress/unaccepted, later tasks ineligible and stages4–5 draft.
All production/NAS/security/VM/publication boundaries remain unchanged.

### Cleanup-loan source correction while preserving live custody

Main now registers the exact actual consumed claim/execution throughout the
resource's underlay loan. Its separate cleanup metadata-health entry accepts
only that current native borrower/key; generic or different executions still
refuse a borrowed resource, and descriptor uncertainty remains a refusal.
Actual pre/post-Popen local regression and wrong-key/claim/execution/unknown
cases pass. The old captured process is unchanged and cannot use this fix.

Unchanged1,415-inputcb5bb8a4 passes731fixture/cgroup cases25.66s(actual77514exit0),
whole lint/format/docs. One private fixture lambda's parameter-name typing error
was corrected without runtime fallback; its31affected cases3.00s(actual77448exit0),
whole types0errors40suppressed99warnings(actual61491exit0), owned lint and
actual3.12 imports/four-source compile pass afterward. Earlier failure726pass/
5private-fixture errors, initial6setup errors from an absent basetemp parent,
assertion lint and typing failures remain recorded in
`.scratch/stg-003/cleanup-loan-health/integration.json`. Counts overlap and are
not an aggregate. The separate two-pin recovery filter3ccb3ecc/testabbfbbc2 is
also integrated with its two3.12 mappings, preserving ordinary filter4787a099
byte-for-byte. Its isolated57/91cases remain source/local evidence pending Main
and actual Root recovery qualification. These additions and ADR links give
current1,417-inputf2ca1775, without retesting or changing live source1b4/1cd.

Recovery owner, strict approval/source program, two-pin fixed stage and actual
cohort/execution are still being implemented/reviewed in isolated lanes. Root
review corrected the recovery-exclusive lock location to one singleton under
the original plan, independent of recovery ID; no draft was run on the host.
The old controller307744/session45592 and mount850 remain LIVE/HOLD. No freeze,
termination, unmount, old-token reconstruction or task acceptance follows from
these source checks. Exact original-OFD probe and all live ownership restrictions
remain in the current interruption handoff.

### Recovery filter and execution-intake checkpoints

The two-pin recovery filter's Main run passes91 cases1.68s(actual26354exit0),
with owned lint/types and actual3.12 import/compile passing. Its exact narrow
post-application receipt is
`.scratch/stg-003/fixture-recovery-filter-integration/post-apply.json`.
This is local filter evidence, not actual Root recovery qualification.

Execution-intake2 packet16f9aaa9 and factory patch110695c8 are integrated
after exact baseline/dependency/golden checks and narrow dry applications.
The new envelope binds unchanged canonical message1 and complete context1
bytes. It performs closed bounded framing/field scanning before JSON loading,
strict inner decoding and immutable context/message comparison. Parsed data
grants no peer, original-identity completeness, Root journal/effect, stopped
custody, Ready or SQL publication authority. Existing inner/reply1 bytes and
seven related golden fixtures remain unchanged. All153 existing example AST
nodes survive the one added inert factory. Source/test3.12 mappings and the
maintained schema/provider/ADR177 contracts accompany the implementation.

Unchanged1,420-input
`248ca4f1052df2f71dfd57c119f23ae816f5880f242aed9d53a7df69d75f0971`
passes221intake/inventory-codec/protocol cases6.64s(actual24043exit0), whole
lint(actual29711exit0), format(actual36511exit0), types(actual6866exit0)
and docs(actual53887exit0). Exact commands, source captures, file hashes and
limits are in `.scratch/stg-003/provider-intake-integration/integration.json`.
This checkpoint activates no normal transport, provider runtime or schema15.

Native recovery source remains isolated and mutable. Early review requires one
shared original-plan recovery lock across distinct recovery IDs, actual delayed
kernel freezer completion, actual source/approval custody before compilation,
two inherited protected pins and post-effect metadata observation independent
of durable absence. Real process/FD/FIFO tests are being added before freezing
the owner/program/stage/cohort/executor packet. No freeze, stop or unmount has
been performed. The original controller307744/session45592/mount850 stays
LIVE/HOLD, and the original failed attempt/history is preserved. The next
actual test needs qualified native recovery followed by a fresh two-export
run using corrected source. No later task or stage acceptance follows.

### Underlay identity quarantine and continued recovery review

Independent real-FD replacement probes reproduced a concrete gap: a failed
underlay identity postcheck set logical failure but did not mark descriptor
custody uncertain, so a later retained SDK observation could open fresh proc
metadata. Exact two-file892d7092 is integrated: resourcea70318f2 and new
test444446e7, with executorfb46d970 unchanged. Failed identity proof now
quarantines the actual slot before returning; repeated checks/closes refuse
that number. Logical body refusal with known descriptors still permits retained
observation while new effects refuse. The test has its3.12 mapping and the
maintained provider guide states the distinction.

Unchanged1,421-inputd830b218 passes792fixture/cgroup cases29.80s(actual7297exit0),
whole lint(actual64389exit0), format1,388files(actual60542exit0), types0errors/
40suppressed/99warnings(actual43060exit0), docs238human35helpers(actual99453exit0)
and actual3.12 stdlib imports/two-source compile. Exact commands/posthashes/
source captures and the capture-atime comparison failure are in
`.scratch/stg-003/cleanup-underlay-identity-integration/integration.json`.
The isolated baseline counterfactual2failed2passed and145candidate cases remain
separate, overlapping local evidence. Adjacent actual pin/proc-descriptor
identity faults are under isolated correction before another NFS run; no test
result waives that review finding.

Complete passive kernel metadata independently confirms the original
controller307744/birth112986399 and mount850 at binding0 still exist. The
unprivileged cgroup reads refuse with errno13; no permissions were changed.
The bounded Root process-local capability-reduction probe separately proves
actual host/self mountinfo rereads and reopens work with only SYS_ADMIN/NNP on
this host. It does not qualify the service MAC/seccomp profile or NFS cleanup,
and the speculative ordinary-stage PID1 DAC problem was not reproduced. No
ordinary-stage change followed. Exact scope/results are in
`.scratch/stg-003/unmount-kernel-views-next/integration.json`. Native recovery
is still source-only; no freeze, stop, unmount or pin release has occurred.
STG003 remains in_progress/unaccepted and all later-task boundaries hold.

### Pin/proc identity correction and pending actual kernel qualification

Exact two-file V2 packet4580036c is integrated after baseline/dependency/patch
and posthash checks: resource3b0faecc and test6bd7984d, retaining executor and
pyproject bytes. Actual original-pin identity/OFD and preopened-proc identity,
read and post-read failures quarantine the affected slots. Known logical body
refusal remains distinct; no global failure waiver or uncertain numeric close
was introduced. Maintained provider wording accompanies these source changes.

Unchanged1,421-inputd124e6ca passes798fixture/cgroup cases27.91s(actual57073exit0),
whole lint/format1,388files, types0errors40suppressed99warnings(actual74574exit0),
docs238human35helpers(actual34261exit0) and actual3.12 stdlib import/compile.
The isolated151cases and baseline6failed4passed counterfactual are separate,
overlapping evidence. Exact commands, source captures and narrow posthashes are
in `.scratch/stg-003/cleanup-owned-metadata-identity-integration/integration.json`.

Actual removed-kernfs qualification is unqualified: two bounded new-owned,
local-only transient-unit requests returned `Remote peer disconnected`, with
no script result. First follow-up showed not-found/inactive/MainPID0/no cgroup;
the second service-manager query timed out. Those client outcomes are never
process-stop proof. Root retained exact scripts/commands and is reconciling the
owned probe state; no further launch follows from a timeout. A third source
candidate exists only as an unexecuted file. Reliable authorized manager
admission/observation and a successful owned kernel receipt are concrete
prerequisites. No service restart, host configuration or security change was
attempted. Evidence is
`.scratch/stg-003/fixture-native-recovery-next/kernfs-qualification-status.json`.

Native owner/program/stage/cohort/executor implementation and local process
checks continue independently. The exact original controller307744/session45592
and NFS mount850 remain held; no recovery freeze, stop or unmount has occurred.
Neither the second export nor full provider/SQL/profile/functionals/final gate
has passed. STG003 remains in_progress/unaccepted; later tasks remain ineligible.

### Actual local kernfs removal qualification

The required local kernel component subsequently passed with a fixed protected
Root-captured source file in a fresh owned q03 unit. Exact source21f4268f and
the bounded Root preparer are preserved with commands/results in
`.scratch/stg-003/fixture-native-recovery-next/kernfs-probe-q03-receipt.json`.
The command and actual service exited0; runtime64ms and peak5.4MiB. This test
created and removed only its own empty cgroup child, with no NFS access.

Actual empty proof preceded rmdir. Retained directory/control CORE5 identities
and cgroup2 mount40 remained unchanged; nlink also remained unchanged and is
therefore not disappearance evidence. Each of the three exact preopened
events/procs/threads controls returned ENODEV19 twice. Root private-manager
postchecks found q01/q02/q03 not-found/inactive/MainPID0/empty ControlGroup;
their dedicated cgroup paths are absent. Original old unit remains active with
MainPID307744, infinite runtime/stop deadlines and SendSIGKILL=no. The failed
forwarded-stdin requests and unprivileged query timeout remain preserved.
Their cause is not established; no host service/security/configuration change
was made. RuntimeMax30 applies only to this local, non-NFS component probe.

This qualifies the strict retained-control removed-generation observation on
the actual host kernel. It supplies no old-controller fence, original-pin
transfer, recovery dispatch, unmount, durable absence, sentinel/semantics,
normal provider/SQL/profile or stage acceptance. The exact original owned NFS
controller307744/session45592/mount850 remains LIVE/HOLD. Native recovery
source/fault tests continue before any such operation.

### Native recovery source package integration

Root integrated only the exact reviewed owner24e/V2c2fa, programc892/V2c716
and runtime47bd/V2c119/V32c82 packets. All18 new final files match their frozen
hashes. Nine additive factories preserve all154 preexisting top-level ASTs,
including execution-intake2; the original factory prefix and old golden bytes
remain intact. Nine3.12 source/test mappings and maintained schema/golden/ADR
links accompany the package. Exact assembly, dependency/posthash and factory
composition records are in `.scratch/stg-003/fixture-recovery-integration/`.

Unchanged1,439-input
`2d1a829c17f676278ab997514c044cc836bf79fc5d44c371bed3f5f024d5b6ec`
passes1,030fixture/cgroup cases33.17s(actual30011exit0), whole lint(actual19021exit0),
format1,397files(actual19197exit0), types0errors40suppressed100warnings
(actual69640exit0), docs238human35helpers(actual98433exit0) and actual3.12
captured30-module import/compile closure with an empty package search path.
All source bytes precede compilation; no application/SQLite/Pydantic import,
Root constructor or effect occurs in that unprivileged closure check. Exact
commands, source captures and limits are in
`.scratch/stg-003/fixture-recovery-integration/integration.json`.

Independent same-inode metadata, actual-FD reuse and post-spawn exception
counterfactuals are preserved. The corrections quarantine observed ownership
loss before cleanup/fresh opens, distinguish known business holds and retain
uncertain child ownership. A suspected F_GETFL issue was disproved by an actual
owned-flock reuse probe; no speculative code change followed it. These are
overlapping source/local checks, not an actual Root/NFS recovery or final gate.

The source-only protected runner and data-only preparer are under review.
Actual qualification must keep one actual owner through prepared child2,
EOF/fence/fresh bound proof and child3 H, then raw return/actual fence/EOF,
durable absence and exact old-controller fence before releasing either pin.
The Root builder's approval map remains unavailable and no recovery capture,
freeze, stop or unmount has run. Original307744/session45592/mount850 stays
LIVE/HOLD. No ordinary provider/schema15/SQL/profile/two-target acceptance or
later-task eligibility follows; STG003 remains in_progress/unaccepted.

### Actual recovery startup refusal before resources

Data-only preparation for recovery593abc34032a38b0fe7896cc0901e338 exited0
(actual10608). It captured reviewed runnerd0af894b,30parent sources and16helper
copies under the same original plan's recovery directory, preserving every
original file. Exact additional reservation is2,780,972B/102names. Final actual
custody is2,536,039B/125names, plus1,093,656B/42future names, within16MiB/1024;
local home/root have41.6GB/27.1GB available. Exact builder/preparer hashes,
commands and counts are under `.scratch/stg-003/fixture-native-recovery-next/`.

The actual reviewed no-deadline recovery unit started as supervisor349635/
birth114033675, command session14312. It is LIVE/HOLD at
actual-native-old-owner-capture with FixtureRecoveryError and null result.
No helper preparation/H/unmount occurred. Complete protected/kernel diagnostic
proves its only nonstandard FDs are the three local diagnostic files, native
ledger is empty and no recovery helper exists. Original307744/45592/mount850
and its original locks remain; original broker freeze is0.

A separate Root read-only exact captured-code probe invokes only host/data
validation, never native capture. Host validation passes; the first refusal is
owner801 `_read_original` line1154: it compares J6's SDK domain-separated fence
digest with a plainSHA of the fence bytes. Actual SDK/J6 uses record.digest.
The probe retains zero readonly descriptors, all native slots-1 and frozenFalse.
Exact trace/probe and full live metadata are in
read-only-capture-guard-probe.json and held-diagnostic-1.json in that lane.
This is a real startup failure, not successful recovery or stopped custody.

The narrow source correction/regression is in progress. The failed new actor
cannot be reloaded or silently replaced. ADR181/provider guidance now permits
only separately qualified pre-resource metadata-actor retirement: actual source/
pidfd/task/cgroup/stableFD/maps proof, no resource/pin/helper/input/ledger and
real exact actor fence. Preserve its captures. Only afterward may a new immutable
controller revision use the same recovery ID and untouched approval/program/
helper profile/empty native ledger; no newID or helper-budget reset is allowed.
The original mounted resource stays held throughout. No actor termination,
freeze, mount change, old-token fabrication or final acceptance has occurred.

### Fence-domain correction and current implementation checkpoint

Exact two-file packet9602a782 is integrated: native owner12bbf26f compares the
existing SDK FENCED evidence to the existing domain-separated record digest;
new test34fd9aef constructs the actual SDK producer and journal event, accepts
its emitted digest and rejects a plainSHA. No wire format, resource grant or
live/captured controller source was changed. ADR181 records this existing
digest boundary and the new test has its actual3.12 mapping.

Unchanged1,440-input
`568f39e802f81aacd1bb30c74a343a2fb80a471e9ab6004721e610adbc92d374`
passes1,031fixture/cgroup cases35.79s, whole lint/format1,398files,
types0errors40suppressed100warnings, docs238human35helpers and the actual3.12
captured30-module closure. Explicit six subprocess exit0 receipts and outer
session17912exit0 are retained in
`.scratch/stg-003/fixture-recovery-fence-digest-integration/integration.json`.
The first completed run's tool output was context-truncated before its session
IDs were retained; its successful logs remain separate. The explicit-exit
repetition resolves only that terminal-evidence limitation.

No native actor retirement or r2 capture has executed. Original307744/45592/
mount850 and failed pre-resource supervisor349635/14312 remain LIVE/HOLD.
The retirement proposal must prove exact new-actor source/pidfd/task/FD/maps/
cgroup state, no pins/helpers/native ledger and actual fence before a same-RID
immutable controller revision can start. Preserve original locks and mount.
Transport2 actual-receipt ownership and paired context-sidecar journal work
continue in isolated lanes; they have not activated normal SQL/provider work.
STG001/002 remain complete, STG003 in_progress/unaccepted, STG004–008
ineligible and stages4–5 draft. All required two-share semantics/failures,
runtime/restore/profile/functionals and final strict web/build gate remain.

### Actual pre-resource metadata supervisor retirement

Root reviewed frozen retirement V2template1b3f61d9 and data-only preparer3592cc53.
The current-boot check joins every original snapshot to the hash-qualified old
plan. Configuring only the unavailable guards yields protected script363c8cfe
and source manifest46ebd68a; the earlier source/configuration proposals remain
preserved. Exact11preparer helper ASTs match reviewed2e21. Actual3.12 configured
source imports pass without native methods. Root's first local configuration
attempt had an incorrect expected AST count13; all11actual helpers were equal.
This failed local assertion and two earlier readonly prerequisite failures are
retained, with no host action from any of those failures.

Data-only protected preparation exited0 and added only3Root0400singlelink files,
44,392B, to the existing125entries/2,536,039B. Both262,144B metadata receipts
and existing42names/1,093,656B future native custody were reserved under the
original16MiB/1,024name limits. No original fixture lock was acquired; the
singleton local recovery metadata lock was released after preparation.

Actual protected retirement session48798 exited0. It qualified exact current
boot, source, singleton349635/birth114033675, native completed new-unit freeze,
stable6FDs/maps/tasks/diagnostics, no NFS/pin/helper resources and empty native
history. Durable before receipt9e9d5a79(31,479B) preceded one retained new-unit
kill write. Actual pidfd death and three retained ENODEV controls proved the
removed cgroup generation28/207840/16877/0/0. Durable fenced receipta814deb9
(6,593B) followed before metadata descriptor retirement. These are operator
metadata-fence evidence, never SDK/helper/resource/Library/SQL capabilities.

Independent Root readonly postchecks exited0:349635 is absent; its old r1unit
is failed/MainPID0/empty ControlGroup. Original307744/birth112986399 remains
active with the same invocation, brokerfreeze0, actual mount850 and original
OFD aliases4/10/11/21 unchanged. Native ledger/inputs remain empty, zero recovery
helpers consumed and all failed r1captures preserved. The original r1command
session14312 finally exited255; that command result is not native stop proof.
Exact commands, source hashes, durable evidence and actual exits are in
`.scratch/stg-003/fixture-metadata-retirement-next/integration.json`.

The original NFS controller307744/session45592/mount850 remains LIVE/HOLD.
Next is a separately captured immutable r2revision under the same recovery ID,
using testedMain568f39/Owner12bb. Approval/program/helper sources and native
history stay intact. A separate protected readonly host/original-data guard
probe precedes any r2native owner capture. Actual NoH2/fence/bound, H3/return/
fence/absence and original-owner fence remain unperformed. No NFS unmount,
old-controller stop, ordinary SQL/provider/two-share or stage acceptance follows.

### Same-RID r2 capture and readonly returned-evidence refusal

Root reviewed r2runner7d4eade6, builder138f9792 and preparerc357fdba against
frozen originals. Existing execution/drain/terminal method ASTs are unchanged;
new immutable role paths, exact metadata-fence joins and bounded retained
exception-chain stderr diagnostics accompany the revision. All30parent bodies
are captured before compilation with an empty package path. Root's separate
actual3.12 source/data check exited0 on unchangedMain568f39/1,440inputs.
Only runtime leafOwner12bb differs from r1; profile/approval/15helpers stay exact.

Configured builder86b83aa1 created same-RID capture proposal0b751d53. Protected
data-only preparationa363c036 exited0(actual86254), preserving every r1/retirement
file and adding35files/1directory/1,112,659B. Actual final custody is166names/
3,731,162B, plus42future names/1,093,656B, under original1,024/16MiB limits.
No native constructor, transfer, freezer, signal or mount operation ran.

The planned separate Root readonly exact protectedr2 guard probe exited1.
Host validation passed; `_read_original`1197 rejected J5 RETURNED evidence
because it compares the plain length-prefixed outcome-frame SHA with the SDK's
domain-separated `outcome.digest`. The earlier raw prepared-frame comparison
passed. Actual SDK `_parse_result` records RETURNED using `outcome.digest`,
whose existing model hashes its domain and canonical body. No historical byte
or digest is being changed. All19native slots remain-1, both readonly FD counts0
and frozenFalse. No r2supervisor/helper/native owner was admitted or started.

Exact commands, sources, actual preparation and failed probe are retained in
`.scratch/stg-003/fixture-native-recovery-r2-next/integration.json`.
The protected r2files are immutable and must not be patched. Next is the narrow
source/actual-producer regression, followed by another readonly complete data
guard on reviewed candidate bytes before any distinct same-RID r3capture.
There is no r2actor to retire and no helper-budget reset. Original307744/
session45592/mount850 remains LIVE/HOLD. Actual NFS cleanup, second share,
ordinary provider/SQL/runtime/profiles/functionals and final gate remain required;
STG003 stays in_progress/unaccepted and later-task boundaries hold.

### Returned-domain correction, full readonly data guard and actual r3 native HOLD

Exact outcome packet0c83a5ab is integrated: Ownerdc4d05cb/testad23a926, actual
SDK pipe/parser/event regression, test3.12mapping and ADR181's explicit existing
RETURNED/FENCED domain versus PREPARED/DISPATCHING raw-frame digest roles.
Historical producers/bytes are unchanged. First local integration preflight
assumed git headers for a valid unified diff, so no code applied; subsequent
missing-validator invocation ran no tests. The corrected exact-path/hash check
and application are retained beside the failed transitional source capture.

Unchanged1,441-input104510da passes1,032fixture/cgroup cases33.02s and six
explicit lint/format/types/docs/actual3.12 exit0 checks, outer67038exit0.
Separate Root readonly candidate9702exit0 proved host/original-data/capacity
guards with actual protected29sources plus only reviewed Ownerdc4 bytes;
19native slots-1/0FD/frozenFalse. Exact records are in
`.scratch/stg-003/fixture-recovery-outcome-digest-integration/integration.json`.

Root then reviewed immutable sameRID r3runneraf364a87/builderd3a4cdea/
preparer3a1eaf99. Previous source0b751 and failed metadata capture536445 are
distinct; all r1/r2/helper/approval/program/history bytes remain. Protected
preparation78697e2c exited0(actual60217), final202names/4,844,240B plus42future/
1,093,656B. Exact protectedr3 readonly guards26920exit0 all passed without native
resources. Source/native commands and capture70050e4d are in the current handoff.

Actual r3unit started as376403/birth114669460, invocationc1ec03b673d844a8acbbe113883085c0,
command4828 still LIVE/HOLD. Native capture transferred original OFDpin5,
acquired recoverypin20 and local underlay8, and actually froze old307744's broker.
It then failed `_append`1782: ledger34 is O_PATH and `fsync` cannot use that OFD.
The bounded retained cause-chain diagnostic exposed the exact OSError location.
No helper, H or unmount was admitted or sent. This is real native custody,
therefore the earlier metadata-only349635 retirement route is forbidden here.

Independent Root readonly diagnostic confirms oldbrokerfreeze1/frozen1,
R3singleton/freeze0, original mount850 unchanged and no helper cohorts.
`ledger/00000001.json` and `.json.pending` are the same787B Root0400 inode500626,
nlink2; file publication preceded the failed directory sync, so directory
durability/native capture completion is unproved. R3retains pendingfile13.
Both pins/underlay and partial bytes remain held. The input directory is also
O_PATH and needs the same source correction before later launch fsync.
Exact facts are in `.scratch/stg-003/fixture-native-recovery-r3-next/integration.json`.

Next is real local descriptor-I/O correction/qualification plus contract/design
for an actual pre-helper native transition, retaining original exclusion, exact
R3pin custody and native fence, and a one-use actual continuation capability for
the partial capture. No parsed history grants authority, no new ledger/RID/budget
reset, no source reload, generic stop/thaw/unmount or flag clearing is allowed.
Rollback implementation requires that concrete review first. Independent
transport/journal293case package is frozen outside Main; manifest3/worker context
and soleSQL/original-checkpoint design progress in isolated lanes. STG003 stays
unaccepted; actual NFS cleanup/two-target/provider/runtime/profile/functionals and
final gate remain, and later tasks/stages remain unchanged.

### Readable publication OFDs and actual Root local metadata qualification

Root reviewed and applied only packet70d46dfd: Ownerf466400c/test10f3497e plus
the3.12 test mapping. Qualified O_PATH identity remains the starting point;
only ledger/input publication roles derive actual readonly directory OFDs by
relative nofollow open, mountID/inode/closed-flags proof before getattr and exact
core/ancestry identity. O_PATH metadata/cgroup/underlay roles remain distinct.
Unknown slots are retained without numeric cleanup retries.

Reviewed contracts now specify independent initial-capture transition exclusion,
actual native failed-actor fence and one-use continuation, the exact20/16-key
inert sidecars, preserved first-event pair, same ledger captured1→captured2 and
unchanged32-event/helper limits. Conservative43future names/1,110,040B includes
one pending-name peak; two16KiB sidecars and lock are also charged before native
acquisition. These are implementation requirements, never manual thaw/stop or
history-to-authority permissions. ADR181/provider/schema/INV026 changes precede
transition implementation; no human page/history is removed.

Unchanged1,442-inputf82c33c0 passes1,036fixture/cgroup cases34.68s and six explicit
lint/format/types/docs238+35/actual3.12 exit0 checks, outer38612exit0. Exact source
captures/commands/posthashes are in
`.scratch/stg-003/fixture-recovery-ledger-io-integration/integration.json`.

Separate actual Root LOCAL metadata qualification passed with protected
qualifierf1ae1da3 and the exact30-source candidate closure. Its metadata-only
Descriptors subclass invokes real `_open_path`/`_append`, reproduces EBADF9 with
the baseline O_PATH directory and preserves its known pair, then successfully
appends/fsyncs through the readable directory and duplicates/writes/fsyncs the
readable inputs directory. No Root ownership substitution is used; synthetic
inert record scope supplies no native Owner/Approval/capture or stopped grant.
No Original/pidfd/freezer/cgroup/NFS/mount/SQL or liveR3 operation occurs.

Owned local base is `/var/tmp/hfcache-stage3-ledger-io-6b6787c1d591`. Its data-only
preparer copied all sources then failed the postcopy census because restricted
AST extraction omitted tuple MAX_FILES/MAX_BYTES constants. The failed source/
error remain. An independent readonly corrected-constant verifier proved all
33initial Root captures/923,365B exact before invocation. Actual qualifier and
postcheck exited0; all31TCB/driver captures remain unchanged, baseline aliases
are preserved and final41entries/929,461B fit the reserved8names/442,368B addition.
Exact commands/failure/results are in
`.scratch/stg-003/fixture-ledger-io-kernel-next/integration.json`.

This qualifies local Root directory IO only. Live nativeR3 remains376403/4828,
old307744 brokerfrozen1, both pins/underlay and mount850 held, zero helpers/H.
Current captured processes are unchanged. Native transition/codec source,
worker-context package and concrete SQL/startup owner loans continue in isolated
lanes. No NFS cleanup, second target, ordinary provider/profile/SQLACK/functionals
or stage acceptance follows; STG003 remains in_progress and later tasks ineligible.

### Inert initial-transition codecs and prospective model guidance

Root applied the reviewed inert codec packetd8494205: four new source/test/golden
files, two appended example factories and two additive3.12 mappings. All163prior
factory ASTs and the entire existing byte prefix are preserved. The mapping patch
was applied contextually to the current pyproject, retaining the prior ledger-IO
mapping; its historical whole-file baseline differs and is recorded explicitly.
Schemas link both20/16-key examples and source/tests. Parsed sidecars remain data;
they create no actual native owner, fence or continuation capability.

Unchanged1,446-input0f8334ba passes1,132fixture/cgroup cases34.84s and six explicit
lint/format/types/docs238+35/actual3.12 exit0 checks, outer35429exit0. Exact
commands, posthashes and before/after source manifests are retained in
`.scratch/stg-003/fixture-initial-transition-codec-integration/integration.json`.
Live R3Native376403/4828 and original307744/45592 remain held, brokerfrozen1,
mount850 unchanged; no native transition, helper, thaw, unmount or NFS write ran.
Actual native transition acquisition/exclusion and SQL/startup original loans
continue in isolated implementation and independent review. STG003 stays
in_progress/unaccepted; later tasks remain ineligible and stages4–5 draft.

On2026-11-17 the user selected gpt-6.2-sol for future work. The existing selector
records that preference; all three explicit model assignments in the unstarted
documentation-remediation plan are updated. Completed plan/task/support history
retains its recorded model. This does not activate the remediation plan or alter
the active Stage3 selection. Independent audit and a fresh docs238+35 check pass;
the external handoff retains the exact disposition.

### Joined transport, journal and sealed input source

Applied the frozen intake transport, custody correction, context journal,
journal descriptor correction and worker manifest packages to Main. The
assembly proves all 23 source, test and golden files match their frozen hashes.
Two factories were appended to the examples module without changing
its existing bytes or 165 top-level AST nodes. Five Python 3.12 mappings were
added. The existing admission, event and launch encodings are preserved.

The source identity is
`a9125293e392bd5bc0e2319457eefaf51a138faf01f0bd66f9665b6c1bf16464` with 1,458
unchanged inputs before and after the checks. All 3,167 provider, storage API
and preflight tests passed in 482.42 seconds (session 84025, exit 0). Whole lint,
format, type and documentation checks and the actual isolated Python 3.12
captured imports and golden decoding passed. The exact commands, source hashes,
initial interpreter error and missing manager import in the first verification
driver are preserved in
`.scratch/stg-003/provider-context-main-integration/integration.json`.

Updated `storage-provider.md`, `schemas.md`, `database-operations.md` and ADR177
in place for received peer custody, durable admission pairing, sealed input and
the backup boundary. Existing profiles and legacy readers remain constrained.
The fixed stage still requires the compatible protected launch3/program2
extension before manifest3 can reach the worker. That implementation is isolated
alongside schema15 upgrade qualification and native fixture recovery. No ordinary
provider, schema15 or NFS activation follows from source integration.

### Original owner loans and checkpoint evidence

The two frozen owner loan patches preserve the existing SQLite owner and
startup lock. Integrated source `c5db51bd18fd8c7676b4bdff4ec3ffb89d1e4b609ef6b716004b47d69a6b95f6`
has 1,460 identical before/after inputs. The 240-case local SQLite and
process test run passed in 102.89 seconds (session 99272, exit 0). Whole lint,
format, typing and documentation checks passed. The exact patch/hash and
command evidence is in `.scratch/stg-003/provider-sql-owner-main-integration/`.
ADR177, INV025 and the database authority guide now describe the original
nonclosing loans, owner ambiguity and transaction outcome boundary.

The original checkpoint codec reuses the existing native identity fields
and mount option grammar, adds exact original claim and inspection scope,
and stores only observed facts. It has no Ready or effect outcome fields.
All 102 focused codec cases and whole static and documentation checks passed.
Actual Python 3.12 also decoded the new bounded golden using a four-source
captured namespace. The first isolated compile caught formatter output requiring
Python 3.14. The final stdlib module has a Python 3.12 mapping and retains
parenthesized exception clauses. Evidence is in
`.scratch/stg-003/provider-original-checkpoint-codec-next/`.

The original checkpoint SQL table and independently qualified live publication
still need implementation. The isolated schema15 maintenance lane verifies the
unchanged candidate fragment first. A composed migration must be reverified
before Main activation. Native fixture transition V1 is a 26-test local
acquisition and exclusion checkpoint. It still needs actual actor capture,
pin transfer, fencing and one-use continuation. V1's source manifest, exact
limits and test receipts are in `.scratch/stg-003/fixture-initial-transition-native-next/evidence/`.
The mounted first export and both retained owners remain held.

### Protected program, browser contracts and schema upgrade

Program2 and launch3 now carry the complete received context through the
protected stage with all seven captured stdlib sources. Launch4 and its fixed
read-only worker take the separate original checkpoint input. Its archive rule
requires the approved mounted binding and grants read access only. Local
Python 3.12 and 3.14 processes exercised the read restriction and refused
write, descriptor duplication, flock changes, shared writable mappings,
networking and fork. The 171-case launch and sandbox suite passed on
`eca6f95449f025ebd75974bacc4a9cae71b082e1a5ba188416386d7b9f5010f8`
with 1,470 identical test inputs. The next type check found four test-only
typing errors. The corrected test passed 29 cases and the whole type check.
Source and test evidence are in
`.scratch/stg-003/provider-context-stage-main-integration/`.

Both typed v3 provider operation routes now participate in the Python export
audit and generated browser decoders. The 122-case wire and preflight suite
passed in session19595. TypeScript type checking, lint and the independent
decoder tests passed. The built real-HTTP read fixture initially passed seven
browser tests and failed on the previous 983-example assertion. After updating
the expected count to 989, the same fixture passed eight tests, including the
original-model roundtrip and four independent malformed-wire refusals.
Run command with prefix `rtk proxy uv run --locked --extra server --extra mcp`
was `python scripts/check-web-read-fixture.py --workspace` followed by
`/home/tyler/Projects/hfcache/.scratch/stg-003/built-read-fixture-context-v2`.
Session55596 exited0. The first attempt, both browser logs and exact successful
summary are in the two `built-read-fixture-context*` evidence directories.
This is source-built Chromium and real local HTTP evidence. Installed reverse
proxy and end-to-end two-share operation validation are still required.

The frozen 62-statement uncomposed schema15 candidate passed 15 local real
SQLite and protected process tests in 141.32 seconds. They cover the selected
14-to-15 upgrade, normal old-binary refusal, an ownership-blocked upgrade, an
actual precommit rollback, retry, backup and restore, unchanged historical
checksums and an unavailable provider while HTTP database edits continue.
See `.scratch/stg-003/provider-schema15-next/evidence/existing15-manifest.json`
for exact source identities, command and scope. The new original checkpoint
row family and its budget and restore validators are being composed against
this baseline. Main continues to select schema14 and has no active provider.

The relocated local payload artifact rebuilt from an earlier source
checkpoint imports under isolated Python 3.12 and 3.14 without its builder
toolchain paths. Its receipt
`.scratch/stg-003/fixture-payload-artifact-pruned-next/integration.json`
records exact inputs, 239,085,528 bytes, 6,251 files and actual loader checks.
A protected artifact qualification and rebuild for the final source are still
required before that candidate can be used on the NFS fixture.

### Selected owner transfer and full-gate regression

The dedicated sequenced-packet registration channel transfers only the two
original OFDs from the current selected owner. It checks the exact controller
epoch, kernel sender, owner inodes and exclusive flock creator. The service
offers the two actual nonclosing loans. Ordinary broker transport still
refuses descriptor transfer. The 137-case local registration, transport,
received intake, owner and read-only checkpoint run passed in 19.79 seconds
on unchanged 1,473-input source
`96f42f7bab690abd32606c9569643b2e906a0090508911a562822f22b64dc88f`.
Scoped actual Python 3.12 imported the source and byte-roundtripped the packet.
Whole lint, format, types and documentation checks passed. The protected
listener remains separate from the active deployment. It still needs the
installed service and artifact qualification and the native execution bridge.

A second process drill transferred real selected schema14 startup and
SQLite-owner loans over the dedicated socket and committed a Library tag
edit while the receiver held both. Both locks still excluded a contender
after the sender exited. Closing the receiver's retained copies made the
locks available again. Session39513 exited0. The exact harness, previous
failed attempts, source hashes and JSON result are in
`.scratch/stg-003/provider-real-owner-packet-next/`. The first harness
timed out during accept. The second reached the receiver and then exercised an
invalid raw projection mutation, which SQLite rejected and rolled back. The
successful run uses normal Library save and readback. It is a local component
check with an absent archive root.

The first `scripts/check.sh --require-web --with-build` checkpoint passed
dependency, wire, format, lint, types and documentation checks. It exposed
11 legacy REST shutdown failures, all `HFAPI023`, before the owned pytest
process was interrupted (session69590, exit2). The retained startup lock
parent could gain child directories during normal catalog or sync publication.
Its original file descriptor remained valid when only the directory link count
changed. The correction keeps exact device, inode, mode and ownership for
directories and the existing single-link and flock checks for lock files.
The 175-case legacy API and original-owner check passed in 75.14 seconds
(session39214, exit0). Gate retry70421 is running with 1,473 inputs
`da9c262ab3c0641b8730f7539d7762bd3693157569b705bd22bf0dad0e0b4115`.
Both gate commands, source manifests and local-capacity details are in
`.scratch/stg-003/provider-owner-registration-next/`. This gate checkpoint
precedes final integration.

The frozen native transition V2 passed 55 local cases and a captured 32-source
Python 3.12 load. An independent review replayed 30 retained descriptor roles
and refused 150 corrupted projections. Its immutable manifest is
`.scratch/stg-003/fixture-initial-transition-native-next/evidence/v2-manifest.json`.
It reaches durable pre-stop evidence and the removed-generation fence in
source. Old broker restore, partial ledger durability, same-recovery-ID
continuation and final cleanup still need implementation and native
qualification. Original307744 and R3Native376403 remained live with mount850
on the first test export. The second export remains untested.

### Composed schema15 and source capture in Main

Main now registers the composed 67-statement migration15, checksum
`8b78f6901fe84172a38a03e65c26ba8f97483928ea07e077874921cee01a76fc`.
The first 14 checksums remain identical. The permanent original checkpoint
row is linked to the exact validation claim and retained physical identity.
Its body and overhead participate in metadata reservations, complete owner
selection, backup and restore. The ordinary validation identity remains
separate. Both evidence families must agree on the original physical core.
A duplicate UUID or unresolved FSID alias refuses another target. Native
publication and installed provider activation remain open. Historical schema14
remains covered as a protected preimage.

The exact schema packet passed 134 isolated tests and a 77-case refreshed run.
The first independent Main overlay hit Unix socket path limits and lacked
Git objects for predecessor subprocess checks. A short owned temporary path
and fetch from the local repository fixed the fixture setup. The 39-case
combined selected-runtime, migration, REST and MCP run then passed in 267.07
seconds. The independent predecessor test passed in 22.70 seconds. Integrated
Main passed 42 actual local migration, original-checkpoint, recovery and
selected-runtime cases in 284.41 seconds (session46918, exit0). See
`.scratch/stg-003/provider-schema15-main-preflight/` for exact commands,
manifests and the failed and corrected runs.

The ordinary program capture fix binds sensitive parent and source descriptors
before first metadata observation. It retains an uncertain actual allocation
and refuses new source capture instead of closing a possibly reused number.
The frozen packet's 423 paired tests and ten actual Python 3.12 fault cases
passed. Integrated Main passed 173 program, stage and transport cases in
17.17 seconds (session8594, exit0). Historical captured provider and test
fixture sources keep their provenance. Installed artifact qualification
remains a separate prerequisite.

The second strict checkpoint (source `da9c262a`, session70421, exit2)
preserved 8,100 passes and 52 deselections before interruption. It exposed
a missing `RequestStorageInitializationConfirmation` indexed-body example.
Long temporary paths also exceeded the Unix socket address limit in real
configuration, job observation and worker fixtures. The container test's one
setup error reported unclosed socket warnings. It passed in isolation, as
did the short-path configuration and job observation reruns. The correction
replaced the duplicate provider observation example with the missing typed
initialization confirmation. The 98-case Main encoding, wire and worker suite
passed on the short path. The rebuilt browser fixture again passed eight cases
with 989 model examples (session12155, exit0).

These Main checks used the same 1,477 checked source inputs before and after
testing, identity `845e8e6bc7a50eecf57160f98a3c31d354bfa0acbf7895356c7eff6021678ba3`.
Whole lint, format, types, wire export and documentation checks passed.
Human dispositions are updates to ADR176, INV026, schema, database operations
and provider guidance. Existing archived material and previous results are
retained. The final strict gate, installed profiles and live two-share
acceptance remain open.

### Native first-export transition and source approval

The V3 candidate passed 63 focused local tests and two captured Python 3.12
closure checks. Actual Root read-only qualification joined the exact 32-source
protected copy, original PID307744/birth112986399, failed PID376403/birth114669460,
mount850 and a remaining reservation of 47 names and 1,159,192 bytes. The
bounded transient R4 unit then ran as PID456652/birth115923697, invocation
`6d0f1cf44423411080ed80a4fd203789` (session86632). Its exact command, source,
Root preparation and preflight are recorded in
`.scratch/stg-003/fixture-initial-transition-runner-next/`.

R4 durably wrote the before-stop record and fenced R3. The actual R3 process
and cgroup generation disappeared. The R3 command returned 255 and systemd
reported signal 9. R4 preserved the first ledger record and pending hardlink
at inode500626, restored the original metadata HOLD, and captured the same
mount and original lock again. It wrote ledger event2 at inode12991229,
SHA256 `a68ca3e90e319a5c9d5781a21844a2a1c15179c7c389db683322f795ad04835d`,
and durably populated all three transition sidecars. R4 now holds the original
lock, new recovery lock, transition exclusion and underlay. The original
broker is frozen again. Mount850 still binds the first test export to the
dedicated managed fixture path. No recovery helper or H was issued. The
second export remains untested.

R4 then held in the recovery program constructor at line243. A read-only
Root reproduction against the exact protected files showed that the approval
owner returned seven path identities, including the file. The source owner
returned the six directory identities. The bodies and full file stamps
agreed. Main now verifies each directory and the final file identity against
the independent approval. The corrected source `b438b9e0` passed an actual
Python 3.12 Root source capture and 19-descriptor loan from those same protected
files, with clean closure. This comparison ran in separate processes without
native custody or effects. The broad focused suite passed 393 tests on the
short `/var/tmp/h.Qbr4yX` fixture base. An initial command named an absent
test file. A second used the default `/tmp` and exercised four fixture paths
outside the recovery path policy. Those attempts and the exact later commands
are recorded with the passive R4 inventory in the external evidence.

The built indexed and database UI fixtures passed through their local Caddy
and SQLite processes (sessions65003 and 37405, exit0). Results are
`.scratch/stg-003/idx15-proxy/result.json` and
`.scratch/stg-003/db15-proxy/result.json`. They establish local browser
and database behavior. Native target recovery, installed qualification and
the final gate remain open. R4 remains held at its original captured source.
Any later recovery path must prove pre-helper custody under the exact current
state and retain interlocks throughout. Use the new R4 facts for resumption.

Two bounded passive passes subsequently matched all 32 original and 76 R4
descriptor records, both process births and namespaces, and the complete mapping
projections. See
`.scratch/stg-003/fixture-initial-transition-runner-next/postcapture-passive-v1.json`.
R4 still holds the source-matched native state. The existing one-use
continuation was consumed. A proposed distinct successor contract preserves
head2, the initial pair, all source and transition files, original freeze1 and
the inherited original and transition locks. It would independently serialize
successors and refresh only the recovery lock after a proved R4 fence to meet
the helper's current-creator rule. The draft and inert data work grant no live
action. Current native hold remains in effect.

The corrected short-path strict checkpoint started in session41098 with
`TMPDIR=/var/tmp/h.zoj3cO` and the previously hashed owned Caddy, certutil and
Playwright inputs. The 1,477 executable source input records matched at start
and midpoint, identity
`801202e68db9f89f3eba6d3b14414918261a6311ebfc1aa10e3a9c60b0ce7a55`.
Dependency, wire, lint, formatting, typing and documentation checks passed.
The main test suite and subsequent build/frontend checks have yet to finish.

The separate provider source overlay exercises the selected SQL owner preparing
the original claim, live registration checks, the bounded executable mapping
comparison and the existing single executor lane. The real Python 3.12 manager
query recovered the exact ExecStartEx argument vector from the owned R4 unit
and rejected the original controller PID. The 79-case selected SQL/loan run,
17-case mapping/claim run and 233-case composed local run passed. The isolated
composition remains short of installed issuer qualification, SQL publication
and continuation, managed target realization and normal API activation. See
`.scratch/stg-003/provider-original-claim-next/` for exact sources, tests and
prior fixture failures. No package is deployed by those checks.

The isolated composition then passed a 190-case checkpoint publication run
and a 75-case continuation and descriptor-custody run. The complete SQL
context must carry the same original physical facts, selected issuer, boot,
operation and lease. The checkpoint executor closes its component descriptors
only after the joined cohort and complete context are bound. The immutable
input files and the caller's original archive lock stay retained. The active
normal validation path awaits the separate tracked ordinary-payload repair.

The strict 1,477-input Main checkpoint exposed reproducible source-test gaps.
The JSON encoding corpus had a stale 296-definition assertion. The two new
provider endpoints were absent from the independent REST security inventory.
Target fixtures used public sticky temporary ancestors even though their
production directory checks deliberately refuse those modes. The privileged
helper fixture also used a source-capture test hook that the tracked capture
implementation replaced. The corrected isolated suite passed 215 tests on
the ordinary `/tmp` path. The seven-test patch and exact baseline/source
identities are under `.scratch/stg-003/fixture-initial-transition-runner-next/`.
A separate 9-case shared budget run passed after accounting for the third
reserved private record in its fixture. Production policy and admission caps
were unchanged by these test corrections. The indexed API and job recovery
failures each passed separate exact-source reruns. Their full-gate failure
details remain under diagnosis. The broad checkpoint is still running.

The owned native capsule built an exact baseline-source wheel offline and
passed a confined CPython 3.14.6 import and mapping process. It tested the
existing server dependency closure and an exact read-only entropy device after
recording two startup refusals. The artifact lane kept both the live service
and SQL registration out of this probe. Rootless profile planning records
reuse of the existing protected image/namespace and projected peer-pidfd
checks. Installed and actual two-export validation remain open.

### Gate completion and native custody source integration

The third broad checkpoint ended with 17,216 passes, 50 failures, 26 setup
errors and 52 deselections in 4,508.21 seconds. The 1,477 input records matched
before, during and after the run. The input digest was
`801202e68db9f89f3eba6d3b14414918261a6311ebfc1aa10e3a9c60b0ce7a55`.
The gate stopped at pytest. The full command, result and failure log remain
under `.scratch/stg-003/fixture-initial-transition-runner-next/`. It exposed
missing wire and REST cases, test-only fixture ownership and descriptor-number
assumptions, a shared-budget fixture mismatch and two process read failures.
The credential-rotation request returned HFAPI005. Its subsequent exact-source
standalone run and the corrected focused run passed. The cause of that single
full-run refusal is still unconfirmed. The separate recovery control connection
closed because its job-outcome read returned HFAPI023. Its server trace shows
item state and later evidence read across two snapshots. The aggregate now
uses one SQLite snapshot for item state and its evidence. A real worker
commit between reads exercises that regression.

Main now contains the immutable V3 initial-capture implementation and the
compatible execution guard ordering. The native module is `b49d3bcc…` and the
compatible recovery owner is `3d95543f…`. The two independent program descriptor
repairs landed at `8b2bfca5…` for fixture recovery and `c2c24653…` for regular
provider source loans. Paths, scope and exact patch hashes remain in the
evidence and interruption handoff. The live first-export actors still use
their historical immutable captures. The first mount remains ID 850 on the
same authorized export. No effect, unmount or second export access followed
this source integration.

The joined local regression suite passed 552 tests. Its one failure was a
new test comparison that included a fresh disposable root name. The corrected
wire corpus suite passed all 20 tests and retains the original no-network and
cleanup assertions. The fourth full checkpoint has begun against 1,481 input
records, digest `bf789d8303acec5079ceadfb0e718eb1499e14831e792561366bd646dce9f3ba`.
Its dependency, browser contract export, style, type and documentation checks
passed. The full pytest, build and browser phases still require completion.
This is a checkpoint on intermediate source. Stage acceptance requires the
complete implementation and actual provider, recovery and two-export checks.

The isolated selected-issuer lane now passes the complete committed frame
byte-for-byte after both application ownership loans finish. Its serial SQL
selection keeps pending managed work queued until the original anchor is
observed. Active or uncertain claims retain the slot. The original checkpoint
can prepare version 3 of the input in the same broker and under the same
archive lock. An explicit second gate binds the retained child and prepared
manifest to the live selected issuer. The short broker condition orders the
stop request against possible release. The actual pipe operation follows the
decision, outside the status lock, with held custody on ambiguity.

The frozen seven-source descriptor patch and its three interpreter mappings
were joined in the isolated tree. The join preserves the checkpoint and
ordinary source owners and keeps parent-only dependencies out of captured
child imports. The focused joined suite passed 247 cases in 24.96 seconds
with clean lint and scoped types. It exercised actual local descriptors,
child processes, Unix sockets and SQLite. Source identities, corrected fixture
failures, commands and the compound stopped-outcome design are in
`.scratch/stg-003/provider-original-claim-next/payload-join-v4-handoff.json`.
The provider has yet to run this source as an installed service. Compound SQL
acknowledgement, manager custody, live recovery and both NFS bindings remain
open in this package.

### Durable acknowledgement and successor preflight

The isolated stopped-result path now derives the acknowledgement from an exact
read-back of the immutable SQL result. The provider checks it against the same
held work, native terminal event and received context before persisting it in
the protected journal. The original terminal event and journal allowance are
preserved. A reopened journal exposes the durable facts without reconstructing
live release authority. The final local suite passed 138 cases in 60.96 seconds
and the isolated Python 3.12 parent and child import checks passed. The full
source identity, prior failure receipts and focused commands are in
`.scratch/stg-003/provider-original-claim-next/stopped-ack-journal-handoff.json`.
Known final closure and live issuer assembly still need completion.

The successor's acquisition and census packet passed 404 local tests on each
of the development and host Python versions. Root repeated the passive actor
checks and obtained byte-identical evidence for the original and R4. A separate
read-only probe confirmed mount 850, original freeze 1, R4 freeze 0, the unchanged
ledger head and absence of all reserved successor names. The local fixture
held 235 files and 6,097,301 bytes. The existing future reserve brings those
counts to 282 files and 7,256,493 bytes before adding the finalized source
capture. All 34 source hashes matched the tested packet, including the older
ordinary source body explicitly distinguished from the corrected Main version.
The complete successor must qualify its final closure before reserving the
immutable protected names. Exact commands and receipts are in
`.scratch/stg-003/fixture-initial-transition-runner-next/postcapture-readonly-review.json`.

### Strict checkpoint and transport closure

The v4 `scripts/check.sh --require-web --with-build` checkpoint completed
17,395 selected Python tests with 52 deselected and passed the three locked
wheel-install profiles. The before, midpoint and terminal manifests identify the
same 1,481 executable inputs. The checkpoint stopped at the browser unit test
that still expected 296 generated wire definitions. The four provider definitions
brought the count to 300. The corrected test compares the exact independently
serialized definition set with the checked-in browser contract. Its rerun passed
4,674 tests, and type checking passed. Separate local checks passed 5,060
component tests, built the UI and passed 16 browser checks. Full Chromium rejected
the first continuation's long temporary directory during the actual zoom check.
The short-directory retry passed with Chromium sandboxing and verified process
cleanup. The follow-on fixture and wheel smoke checks have their own receipts.
The final gate on assembled source remains required. Commands, input identities,
and failure and correction receipts are in
`.scratch/stg-003/fixture-initial-transition-runner-next/gate-v4-result.json`.

The isolated provider's joined mounted-manager and command-custody seams passed
358 local cases with identical 1,499-file input manifests. The subsequent
transport changes gate new receipt aliases after the acknowledged outcome and
retire operation-specific peer pins only after the durable acknowledgement and
native fence. They preserve the selected service registration and keep the
original archive lease held. Local component checks passed 90 cases before the
final replay and closure regression cases. This source is isolated from the
installed and held provider. The first test export remains mounted under the
existing native custody. No payload has been written, and the second export has
yet to be exercised.

The short-path web continuation exited zero. It passed the sandboxed actual
zoom check, the real HTTP React check, all four owned Caddy/Basic/SQLite fixture
checks, and 16 installed-wheel smoke tests. The corrected Main manifest differs
from the failed checkpoint by the single wire-set test. These receipts are
separate from the final full gate.

The selected-provider overlay now preserves the original ACK object across a
concurrent exact repeat, retires both operation-specific peer roles without
closing the selected two-flock registration, and accounts for receipt memory in
both selector completion orders. A fresh selected application session can
acknowledge the exact existing SQLite result without appending health or identity
evidence again. The isolated actor attempts the actual archive lease close once
after durable SQL and native closure and releases the active slot after known
close. An ambiguous final alias close retains the active item for reconciliation.
The joined local run passed 78 cases, including nine new finalization cases.
Earlier joins passed 37 peer/journal cases, 15 selected SQL cases and 119
registered-issuer cases. Counts overlap. The normal installed provider and
managed create/drain workflow remain open.

The successor handoff packet passed 421 cases on each Python interpreter. The
assembled continuation preserves the exact two-event recovery ledger, confirms
the transferred OFDs, appends capture 3, and keeps both transition barriers
through the owned absence and original-controller fences. The integrated local
suite includes 425 cases. The exact 34-module operator candidate is in the
owned recovery-join evidence. An actual read-only Root source preparation check
verified the two live process births, the first export's same mount binding and
the protected ledger prefix. It measured 248 retained files and directory
entries and 6,097,301 bytes, plus 41 entries and 1,396,438 bytes for the source
packet, and the existing 47-entry and 1,159,192-byte future reserve. The first
preflight read incorrectly expected a nested event dictionary and stopped before
filesystem writes. The corrected preflight passed. This paragraph records
preparation only. No successor process or recovery helper ran in these checks.

The independently re-read protected packet passed local install verification.
The constrained successor `hfcache-storage-post-capture-test-3ed0d2119f8f-593abc34032a38b0fe7896cc0901e338.service`
started as PID 576267 with birth 117159815 and invocation
`64a93e9acc8345ce8971a36570804dc8`. It held at historical source inspection
before requesting any freezer, donor transfer or helper work. The preserved
before and recaptured records identify different source roles in the same R4
capture. The transition record identifies the transition-owner module, and the
recaptured record identifies the physical recovery-owner module. Comparing the
complete source objects for equality refused the valid historical pair. Read-only
Root evidence confirmed all four common fields agree, the original is still
frozen at 1, R4 is still unfrozen at 0, ledger head 2 remains and mount 850 still
binds the first export. The R5 census has 21 descriptors. Its sole FLOCK is the
postcapture exclusion and it holds no mounted archive descriptor or transferred
original/recovery lock. The three postcapture outcome names remain absent.
Recovery now requires correcting the role comparison and retiring only the exact
preeffect successor with durable independent ownership and stopped evidence. The
R5 capture and source remain historical artifacts. See the recovery-join
`evidence/r5-observed-1.json` and `evidence/r5-held-source-history.json` receipts
for the actual kernel and source facts. No recovery helper or NFS payload ran.

The fixed preeffect retirement passed 14 owned local tests on each Python
version. Its actual Root command exited zero after 2.714 seconds and published
the terminal fence `60c59d1e081d4d55b9ab3dd682dfedf8aea110531df3a82a1c10e8c32d446188`.
The R5 wait session exited 255 after the bounded native stop. A separate actual
read-only check confirmed PID 576267 and its exact cgroup are gone. The earlier
recovery and original process inventories, protected source records, ledger
head 2, shared exclusion filename and first mount 850 were preserved. Zero
recovery helpers were used. The retirement's durable receipts and exact input
hashes are under `recovery-join/evidence/r5-retired-handoff.json`.

The first R6 source packet was installed as immutable local preparation and
never launched. Its actual read-only rehearsal found four composition issues.
The retirement record binds the source manifest digest. The ledger and two
other local probes must capture parent mount identity before opening a pending
child descriptor. The existing original fixture lock contains a 45-byte marker,
which the revision verifies exactly alongside its physical identity. The
corrected read-only rehearsal passed under host Python 3.12. It matched the
distinct historical source roles, all 76 descriptors and ledger head 2.
The revised runtime also waits through exact cgroup metadata convergence and
uses a separate helper source loan owner. R6 remains historical local source.
The newly named R6b packet retains the same plan and recovery ID.

R6b passed 441 owned local cases on each interpreter after correcting the
test doubles to accept the converging-generation argument. Its exact installed
read-only rehearsal passed against all 76 R4 descriptors. The actual bounded
R6b service started as PID 592858 with birth 117384097, invocation
`720027c54615487db892f8e81b4e0b86`, and wait session 5163. It completed the R4
freeze and four descriptor transfers. It then held while building the durable
before record because a dataclass conversion supplied tuples where the closed
JSON codec requires arrays. No before file was created, and no R4 fence,
helper, archive write or unmount ran. The before writer now takes the validated
partial record from the original immutable JSON body.

Read-only native evidence recorded 44 R6b descriptors, including its own
local exclusion and the original, recovery, inherited transition and underlay
copies. The original and R4 are both frozen at 1. Mount 850 still binds the first
export. Ledger head 2 and the original records remain, and all three postcapture
effect sidecar names are absent. The actual R6b program remains held. Its
bounded retirement must prove the exact shared OFDs and that the earlier
owners retain them through the retirement. The replacement must observe R4's
already completed freeze. The exact source and process receipts are under
`r6b-join/evidence/r6b-held-handoff.json`.

The R6b prepublication retirement passed 19 owned local cases on each Python
version. The constrained native command then exited zero in 4.267 seconds and
published `015e43a71a735d15971e18580572cdb476a61dd1deb0f358729704768562e110`.
It compared actual kernel-transferred OFDs for the original, recovery,
transition and underlay roles before stop and rechecked the surviving owners
after removal. The original and R4 remain frozen at 1. Mount 850, the same
ledger head 2 and the protected history were preserved, and the R6b wait
session exited 255 after the native fence. The fixed before writer uses both
the partial record and mount object from the preserved transition body. A
real captured-source regression exercises the writer and refuses each old
tuple projection independently. The R6c successor uses R4's completed
freeze. Its exact compiled source passed 444 local cases on each interpreter.
The actual readiness and retirement receipts remain separate from these tests.

On the selected-provider overlay, 580 local tests passed across the joined
SQLite issuer, original checkpoint, archive lease finalization, bounded helper
gate and manager proof. The before and after 1,506-file inputs agree at
`6600cba887f4aa541cbeb9588e97e183df0efe3769bad46c23430565325825e4`.
A later isolated protected ordinary-effect source profile also passed 445
focused tests and the closed ten-module host Python 3.12 check. It supplies
no launch or effect permission. Assembling the installed provider and
validating actual managed operations remain in scope.

The exact R6c protected source passed the actual read-only preview, then started
under the constrained test unit as PID 601065, invocation
`f7cbab475398438793b4df9d951bbdbe`, wait session 78594. It published the durable
before record, proved the R4 process and cgroup gone, handed off the recovery
lock and committed ledger capture 3. The first remaining helper was admitted,
prepared, aborted before H, and actually fenced. It recorded the binding still
present. The last authorized helper is reserved in event 9. The original
controller remains frozen at 1, and mount 850 is still present at this
checkpoint. Current kernel, source and ledger evidence is linked by
`r6c-join/evidence/r6c-progress-handoff.json`. The unmount and final barrier
release require their own actual observations.

R6c recorded dispatching event 11,
`9b407b0c8de5054938784bf0466fe6a11c836718be30f59354d6ccd08cf0dc71`,
for the last authorized helper. It then held when its post-dispatch source
validation required the full mount table to remain equal during a local
protected file open. Independent reads of the host and observer mount tables
now show the former mountpoint, both approved export sources and the previous
NFS device absent. The helper (PID 603888, birth 117546343) still owns its
exact scoped cohort and output descriptors. R6c (PID 601065, birth 117497599)
and the frozen original controller remain alive. These observations establish
current mount absence. Treat the dispatch as consumed. Resume only through
the retained exact generation and custody records without another effect send.

The bounded read-only commands and actual receipts are listed in
`r6c-join/evidence/r6c-postdispatch-handoff.json`. The last ledger event, the
runner's failure log and the independent process and mount census are preserved
separately. Neither the second export nor any archive payload was accessed by
this drill.

A protected-scope read-only observer matched the original supervisor reader
and helper writer for pipe inode 10564744. It copied the same 693-byte frame
twice with Linux `tee` into a private pipe and left the original bytes unread.
The independently qualified frame reports `returned-ok` with no errno. It
matches the exact sealed launch, helper generation and immutable records 1–11,
including domain ledger head
`0323a26d5b7ced1b9cab896f11a62b3f5fba9cba168e561e8e8e67a23512e4ab`.
A fresh dual-view sample confirms absence with the original local underlay
mount still present. The first export's native control unmount is now observed.
The helper and original controller still retain custody until their actual
terminal fence and release. The original wait session remains active.

The read-only ledger observer's first version rejected the preserved
`00000001.json.pending` name. The corrected observation verified that it is the
original two-link inode, the bytes of all 11 events and the exact retained
result and readiness channel readers. Both attempts and the unmount outcome
are linked by the postdispatch handoff. No new helper or unmount was requested.

The exact native custody preview then compared the four real lock OFDs and
the retained local underlay and output channel readers. The first preview
rejected the original fixture lock because it expected Root ownership. The
corrected preview verified the recorded UID/GID 1000 and 45-byte marker
metadata for that exact older inode. The other three lock files are Root
owned. It compared the original, supervisor and helper aliases by actual
open-file-description identity and rechecked the retained return frame. All
preview copies closed while the prior actors retained their roles. The
nonchild stop and release mechanism still requires qualification. See
`r6c-postdispatch-join/native-custody-preview-v2.json` and the linked
postdispatch handoff.

The selected provider join is now integrated into the working tree. Its
80-file promotion manifest has SHA-256
`333a82c811d8e1c3f57a562da7cf8c57a3d66588be26b7f1c2afec3fe2d207e4`.
It includes original SQL-owner registration, stopped result custody, manager
observation, protected ordinary preparation and the operator REST journey.
The candidate's first focused run passed 3,653 cases and exposed three
failures. The shared-cohort test still constructed the earlier descriptor
owner. The isolated checkout lacked the actual schema14 predecessor Git
object. The browser audit needed a new source pin for the private app
startup addition. The regenerated browser contract has the same 300
definitions. The corrected candidate passed 613 focused cases, including the
actual predecessor process, and the shared-cohort check passed its 18-case
rerun. The working tree then passed static, format, type, documentation and
browser-source checks. The broader working-tree regression passed 3,721 cases
in 1,085.73 seconds against unchanged 1,719-file source identity
`75a6f2ccf0541da15fe50b0b11eabf4e317ad3583e53bf1d906b6a88de3ec51d`.
These local results precede qualification of the installed runtime and the
two-export procedure.

The same-RID continuation now has a read-only actual kernel composition
check. It joins the four exact cgroup generations, the original frozen
broker, all donor OFD aliases, the historical hardlink pair and the unconsumed
693-byte outcome. The native preview verified and closed 41 temporary
descriptors while the three existing processes remained in custody. Six
private durability records passed 31 scoped cases on each interpreter. The
records preserve the historical dispatch and distinguish stop and release
decisions from the physical outcome. The isolated data capture remains
unselected for execution. Live terminal retirement and the paired drill are
pending.

The fixed same-RID native continuation completed with exit 0. Its protected
runtime approval is
`9454361e741eac2e22b36be690b37f0b72e72214de993135ca4cf9124f32a13f`,
runner `115934342973c68aca848569a4987bafb89df9a16eb74249b4025a97e456c23b`.
The actual service ran as PID 633051, birth 117973728, invocation
`d2ac51a407034b48bc559de9a9942b42`, wait session 15393, in 1.323 seconds.
It preserved the historical ledger through dispatch 11 and its initial
two-link inode. Six append-only physical-custody records qualified the
helper's exact exit, the stopped predecessor and channel EOF, and the original
controller's fence. The terminal result records actual closure after the
durable release decision. R6c's earlier wait session exited 255 after its
exact stop. The older original wait session is no longer addressable.

A separate Root-scoped read of the padded terminal records, mounted-binding
absence, process/cgroup names and all four original lock paths passed. It
reacquired and closed each exclusive FLOCK on its original inode. All four
exact actors and associated cgroups are absent. Both kernel mount views agree
the first export is absent. The independent receipt SHA-256 is
`a8b300a9bf31a40bbc25d09f8ba84592854831736c67586fa41088328524af39`.
This closes the failed first-share control drill. It supplies no archive
payload validation, SQL Ready state or second-export evidence. Exact commands
and earlier read-only preparation failures remain in the current handoff.

The next actual native fixture `6bc7fbed6e42` passed paired control for both
approved exports. It used capture
`8f6ee6b79d0a68117bf017311158448cb34ac4be1a2eed1fb6c644420f2a9a51`
and runner
`91c0641ab8c34e3ec266d905995d8b55916825cb1cba5cc9f248733bbb479b40`
with the 24 preserved fixture source bodies. The protected preparation
verified the prior terminal gate and wrote only the new owned local fixture
inputs. Native controller PID 636344, invocation
`08650d88ff324379a64291d3a7b6f842`, completed both serial admissions with
wait session 42524, exit 0, in 71.144 seconds.

The actual bindings were
`nas.lab.cross.solutions:/mnt/tank/huggingface-archive-test-1` on
`/run/hfcache-stage3-fixture-6bc7fbed6e42/managed/binding-0` and
`nas.lab.cross.solutions:/mnt/tank/huggingface-archive-test-2` on
`/run/hfcache-stage3-fixture-6bc7fbed6e42/managed/binding-1`. The native captures
record NFSv4.2 TCP, server 192.168.10.4, client 192.168.10.90, `hard`, `rw`,
`nodev`, `nosuid` and `noexec`. The kernel reused numeric mount ID 850 and
device 0:114 after the first unmount. Distinct source and managed-path
identities remained authoritative throughout. The plan binds both shares to
one NAS capacity domain. Both mount and ordinary unmount calls returned
success and had the required actual helper fences and absence.

The independent postcheck passed against both exact bindings, 25 unchanged
captures, the two durable admissions, final empty process scope, absence
of mounted aliases and release of the fixture lock. Its receipt is
`3f4140bfa0c7a2b42c9606f984d2bafd3037f15f3b7399a4b9d35e22aaece4a7`.
The native result and retained capture bodies are linked through the
paired-control handoff. This run performed zero NFS payload writes and
did not initialize any archive. File permissions, sentinel acceptance,
required hardlink/rename semantics and installed provider integration
remain separate.

The ordinary parent preparation, scoped raw return and manager reservation
source packets also passed 820 focused cases as one isolated composition
and were integrated into the working tree. The 14-file reviewed patch
`a2540126a8efe01b07ed72811bfa009dae909c5d320e6f441fe54089c518eade`
retains the existing single execution slot and exact descriptor custody.
These sources supply no live ordinary effect release. Their tests and
current limits remain separate from the actual paired control fixture.

The working tree now corrects the actual recovery send/observation race.
Before dispatch, the protected scope and real binding still receive full
validation. The after-send check and pending result poll use the exact
retained execution and known descriptors while the authorized unmount can
change the mount table. Full scope checks resume before recording the
return or proving the fence. The first local regression setup omitted the
required frozen/abandoned-removed state and correctly refused. The corrected
focused recovery suite passed 186 tests. This source correction leaves the
historical immutable captures and actual receipts intact.

The unprivileged missing-mount drill then used the exact paired admissions and
both real kernel mount views with the current product preflight. Both former
binding directories remained present and empty. Each exact mount check refused
with `mount-absent` and preflight `HFMNT002`. Sentinel, writability, hardlink,
rename, reference replacement, staging and capacity operations were skipped.
The local underlay inodes and contents were unchanged. The initial observer
passed an unframed record body to the strict admission decoder and was
corrected to use the actual complete frame. The native absence result
`773dfc1b4bbc4545cba007eb092d2ae76ed80d2fa336a167ec50e437d6cc5bf8`
is linked separately from control and future payload results.

An intermediate strict `scripts/check.sh --require-web --with-build` run
is active on the independent source snapshot
`fada34d75dfd64afe4bfd15ee3a49bfb2e777061c12e6f564f0f94b836ad3489`.
Static and documentation checks passed and the Python suite is running.
The owned short test root avoids the earlier Chromium socket-length failure.
Filesystem capacity was checked against the previous run before launch.
The newer shared exclusive child-creation path passed 173 focused tests on
the working tree. It reuses the production guarded mkdir and exact inode
checks and keeps any partial child. The source snapshot precedes that change
and is not the final assembled gate.

The current selected-issuer startup retains and checks the native artifact
approval against the canonical database selection identity. It checks the raw
authority barrier separately in the lifespan before opening SQLite or offering
the original lock descriptors. The joined local startup, REST and wire check
passed 198 tests using `--basetemp=/var/tmp/hi.S0T4JXwe/t`. The first run's six
socket-bind failures reproduced the Linux Unix pathname limit under its longer
pytest root. The passing log digest is
`8057d4943c1fe0ed9cefe3076e1d04ad7cf175158fed05a4f2d22864e96ac390`.
The installed Root listener and real service profile remain separately required.

An updated Python 3.14.6 wheel and closed local artifact were built from the
then-current source. The unprivileged import-only probe verified all 7,080
artifact entries before and after, 815 in-capsule import origins, 13 mapped
files, and actual Landlock ABI6, no-new-privileges and seccomp. The probe
refused Internet and Unix sockets as scoped for the import-only test. Its
artifact manifest digest is
`9d48ca38e8c53f4d7f27d1ee18b3cc3ca90c8806d8c322626cea68ee359accbf` and
result digest is `37fd46cc52a836f1cf13dd577a08300ec27433b9b7984a205e000a5a4173736e`.
Its isolation did not exercise a listener, registration, SQLite or NFS.

The joined working tree now has the scoped ordinary helper `OMP1` readiness
and one-use writer reservation from source patch
`3eb9b07987394d1aadceade014e06001cfe5d88f0dedaca0a2524cc82cb79f58`.
The isolated source ran 849 passing checks, including six local registered
actor and child runs. This reserves a retained writer only. Ordinary effect
dispatch and installed authority remain pending. The owned fixture creator
and its shared slot reservation are now integrated from patch
`60966c3fc2d20eaf67a2e3226d59a23950f9ffdb26acb5510a76c03d77aee233`.
Its local worker proof used actual directory operations with substituted NFS
and protected launch facts. No new real share writes ran. Native launcher,
process fence, durable creation result, archive phase and payload validation
remain required before the paired fixture can exercise NFS mutation.

The late-listener and disjoint authority-marker correction joined Main from
`a53fcb44798b731abcc7b3a552dbcdc6dabb6c6758221ff152cffa697cccbfc1`.
Its isolated 225 checks include a relocated capsule using actual Unix HTTP and
selected SQLite with a local Root file/peer role substitute. The exact capsule
refused unprivileged file custody. The native registration-only `SO_PEERPIDFD`
source packet `20b0ef576ddadba226c4b7f3279f160cd2d0d6a646b4c7a769d7493daa3a58c3`
uses the kernel's exact connected peer and checks the matching credentials
and retained live pidfd without a cross-UID proc lookup. The isolated fixture
suite passed 47 cases, including an actual kernel pidfd and false-peer refusal.
The owned installer candidate still requires an existing approved confined
service principal meeting the manager and exact group proof. The current login
principal includes an extra group. No system account or host policy was changed.

The real local fixture filter tests passed on Python 3.12.13 and 3.14.6 in
the joined 203-case run. The first two runs revealed CPython/glibc directory
descriptor duplication and close-on-exec requirements. The final filter allows
those narrow operations for other descriptors while denying them on the original
FLOCK, as well as denying later exec, fork and network. Local controls observed
exclusive creation, unchanged adjacent content and the independently held lock.
The 193-case plan/issuer/custody run passed after adding the separate plan2
artifact capture, preserving the original plan1 control contract. No plan2
control effect may run through the existing plan1 entry.

The native fixture archive entry source joined Main from
`d27ba3da83adbaa17f17f2490cd0ac8e098ff28570ec815f49b79e1b6aed07e5`.
Its 551 isolated cases used local/substituted host evidence. The source requires
the actual creator fence and actual control absence before the exact owned child
mount; cleanup uses that archive mount's distinct resource claim. The creator
now keeps its shared slot through the native fence and durable record closure.
Remount continuity retains observed NAS ownership, separately from the effective
service IDs. The explicit initialization body uses the existing sentinel-last
transaction after proving the derived child remains genuinely empty. Preserve
unexplained content and initialized roots on refusal. The joined local archive,
confinement and dispatch regression passed 266 cases.

Ordinary native dispatch source from
`dd9ec5ee80dac567d37f6fa0667b99c1cbe879a13c6f8d6552321477231af30a`
records possible effect before the exact one-use release, verifies the typed
return, and retains the actual child and original lock after success or
ambiguity. The 856 isolated cases used actual local control pipes and an inert
backend substitute. Actual stopped resource proof, mounted archive validation
and SQL acknowledgement remain required for a terminal product result.

The first strict checkpoint `fada34d75dfd64afe4bfd15ee3a49bfb2e777061c12e6f564f0f94b836ad3489`
exited 1 after 17,745 Python passes and one schema-inventory failure. The two
issuer artifact examples were private codec fixtures in the public fixture
directory. Both exact JSON bodies moved into the established private directory.
The corrected generated-model, private artifact, and payload scopes passed 404
checks. A second strict checkpoint
`6595e5397c29edcab0d8edd5f654dd23a8a595f60dc0d266a37d4ab200ec7fd6`
stopped at the browser source audit after the guarded archive mode-setting
change. Reviewing and refreshing that pin changed only the generated
`source_digest`. Both failures precede build and browser acceptance.

The plan2 reservation packet
`934e186c1c51d7ae51b883429613b9968a9529e2ea9a703e356b36e0478890ce`
passed 546 isolated checks. The joined plan2/provider/issuer scope passed 605
checks. The archive process packet
`36f667a018fc0b9ad02d4d725b35d0bc8a4520c31d72f9ccfc3d413ebc037d37`
passed 45 owned cases, including actual local confinement and the two synthetic
NFS binding indices. The joined workers and golden checks passed 707 cases.
The exact paired-payload capsule was built offline with 7,090 inventoried
entries and manifest digest
`88f22bd07d6d2efbcee38da53060453fc8c653b87c75a3f079911ad1141d99bc`.
The proposed protected runner keeps distinct creator, initializer and validator
fences and requires a fresh recorded host/executor mount sample before every
effect. It budgets 131,300 payload bytes and 62 owned NFS names across the two
bindings. The native runtime, actual mapped permissions and payload results
remain unqualified on NFS. No further test mounts have run.

The native fixture candidate `aa96dd857cb1` passed Root-local qualification of
its exact protected program, 7,090-entry immutable artifact, selected plan,
and original fixture FLOCK. The first preparation attempt refused because the
owned program directory used `program` where the current provider requires
`sources`. The exact files were identified and moved as one directory. The
qualification receipt `ad0b4375cd6516596ae94e31fa13179e628e8f14d6dca7dc1a02ab9e2c48d43a`
was produced after actual native descriptor and fixture lock closure. No mount
or payload write was run. A separate actual executable check started the staged
CPython 3.14.6 bootstrap as UID/GID 1000 with an empty supplementary group list.
It refused the actual unmounted owned path. The first check used an extra
`O_NOFOLLOW` status flag on the borrowed descriptor and refused before the mount
comparison. The corrected check retained the same physical directory with the
provider's exact descriptor flags and returned `mount-absent`. Its log digest
is `105ffb1cedd61a2c215426eff45e05394e55579169499aa86f71f263902892ae`.

The artifact inventory now retains already-proved parent directories while
hashing the complete closure. One Root-owned fixture comparison with the exact
installed files and reviewed updated artifact source took 14.53 seconds to
capture and 14.16 seconds to revalidate. All 121 related local tests passed.
The measurement receipt is
`c7ab9cf549afe32c65ce7feea803d8edfc0d4a2337c1fae6c95badde42a85e10`.
The native test fixtures still use a separate role from the installed Library
provider.

The strict intermediate checkpoint with normalized test types passed lock,
browser IR, lint, format, typing and documentation checks, then collected
17,828 Python cases. Its tool session and process vanished during execution
without a terminal gate result. The same frozen inputs restarted under the
owned user test unit `hfcache-stage3-check-b8a2b9520c65.service`. The terminal
failure and separate log are recorded below. Stage 3 acceptance remains pending.

The exact owned Root test service for `aa96dd857cb1`, invocation
`9941f34de58d4f399c03b663c53a157c`, passed actual unit, cgroup and fixture
pipeline qualification with the optimized artifact capture. It reserved 22
serial cohorts and the 131,300-byte, 62-name payload budget. It performed zero
admissions, mounts, or payload writes. The unit exited normally. A separate
nonblocking FLOCK acquisition passed, the owned cgroup was absent, and both
approved export filters returned no mounted source. The scoped service log
digest is `63c9c47b1344c62a810993ac419a9b3feca16a66fefe45c9165135f61d701a24`.
The exact `systemd-run`, scoped journal, FLOCK and mount checks are in the
interruption handoff.

The shared pre-dispatch payload abort fence from patch
`d25b60e518b09a1bb7320db0a38f2728f43984e30dd26e9399138869c951a2d5`
is integrated. The first joined version passed 196 fixture executor, journal,
resource and payload checks. These exercised real local processes and a local
durable journal with substituted mounted resource and cohort facts. A refused
startup now drains after exact stopped custody. A worker that received release
and then failed needs its own stopped outcome, preserving any effects. The
paired controller also handles exact mount absence without holding an already
settled resource. Six local orchestration cases passed with explicit owner
substitution. Actual two-export payload execution remains pending.

The joined post-release fixture packet
`7948ce1e34ee868250d8730fd36533410d322691227cb18bf602c881665b362a`
records `EFFECT_UNKNOWN` and the stopped fence for the exact joined stage
failure after a confirmed dispatch. It preserves any partial fixture content.
The joined fixture scope passed 203 checks and seven local substituted
controller cases. That path remains untested on actual NFS.

The Root-owned actual paired candidate `2f0c75ec55a1` qualified a 7,090-entry
payload artifact and pinned all 34 native source files. Prelaunch receipt
`66d5e0abde9469b4eafc27774e7080587aca47f1306f704986a84ef5a96a66b8`
records both empty local underlays, zero existing fixture mounts, and the
original zero-byte lock, acquired and closed. The exact protected program
started in `hfcache-storage-provider-test-2f0c75ec55a1.service`, controller
735437, invocation `45a96100629a4ef897c0652970a86180`. The first mount helper
735765 exited without a `PREPARED` or `DISPATCHING` record. Its exact cohort
is empty and the held controller still carries the fixture FLOCK. Both
approved exports are absent in current mount-table checks. No payload code
ran. The frozen controller entered its conservative hold. The read-only
comparison of the exact program and plan reproduces the refusal. The native
helper's first parser allowed only the control plan format, while its
coordinator supplied the payload plan. Separate actual evidence and the
qualified retirement prerequisites are in the interruption handoff.

The native parser now accepts both closed plan formats before compiling any
protected helper source. It requires the artifact digest for the payload
format and refuses the field in the control format. The exact failed plan
passes the corrected parser. The first focused joined run passed 196 cases,
including protected source capture from actual local descriptors with a Root
provenance substitute. The corrected controller distinguishes no-H failure
from possible effect and attempts the same-owner stopped fence before terminal
reporting. A fresh actual NFS run requires resolution of the original hold.

The ordinary retained-mount revalidation packet
`212a7acd6e01ffd445724a2ad4906464bfc517d78198b2b86a0c05467b675330`
and rootless owner registration packet
`f4ec300ea6ac6ec13c5a5947cc9f5a16f54f88c6dabc42cf892b97f580d0731f`
are integrated. The first joint regression exposed incomplete native issuer
metadata in five local adopted wire tests. The test setup now represents the
same typed native issuer for both lanes. The corrected adjacent run passed 62
checks with actual SQLite/Unix transports and substituted protected service
roles. The composed rootless packet exercised exact pidfd and original lock
OFDs in three real local processes. Whole-tree typing passed after normalizing
the test fixtures. Installed launch, policy, and actual NFS qualification are
still required. Managed unmount and the serial selected provider driver have
separate source work underway.

The first actual read-only retirement preview exited 74 while checking the
held controller's descriptor inventory. It closed every observer descriptor
and spent no stop or freeze authority. The exact two original journald
descriptors exposed the native zero-rights field `scm_fds: 0`. The corrected
preview accepts that field only on those two measured slots and retains the
complete raw descriptor hashes. R2 sealed capsule source index
`57edd7eea288b36ed52cd5f88e7e078e35d29ed5495a4183a1e017905905c6b6`
passed the same restricted host read-only qualification in invocation
`24844cc2c82c4539816a561cbab46c76`. The failed preview and R1 sealed inputs
remain available.

The restricted successor invocation `bc06d4f2232a409685a3b2aa427d155f`
retained the original fixture lock through the one exact broker-only stop.
It published its protected `before-stop`, `terminal-fenced`, `release-intent`
and `original-released` receipts. The independent host postcheck verified
the original controller, helper and successor generations gone and both
test exports absent. It acquired and closed the original fixture and retirement
serial locks by their exact local identities. The independent receipt is
`d74b1fe333fbb2a496b63918031ee99d8c2ec6bf2732fd13ac4318e4fb397e5b`.
The original fixture never dispatched a mount. There was no unmount, NFS
write, replay or transfer of its admission to a new plan.

Corrected fixture `edfc6b4fb640` captures 34 exact protected sources including
native stage `e4f7cc9b118450b8961d87bedfc802a0ea937cf815e50af2df5817e012e75d91`
and the separated approved 7,090-entry application artifact. Its protected
prelaunch verified the independent predecessor receipt and its original OFDs,
both absent test mounts, and the new fixture lock. The prelaunch receipt is
`cb338b7befc34f779e251ee041a86041ecfac9479923365f62a013cd386432db`.
The distinct owned provider service started invocation
`4d6874497b7f493694d498bbbe3a3af1`. Actual NFS acceptance depends on its
terminal native and payload results and the independent postcheck.

Joined provider regressions on source manifest
`c9ca273d10543ecdcd5e557189789ff60f3fcfdbef7f85413b568735e957e19f`
passed 3,686 cases and failed 17 no-effect completion fixture cases because
their manually constructed executor omitted the optional archive grant.
Restoring the same initial field as the real constructor produced 20
passing completion checks. The failed full scoped log digest is
`4568b3be0128f366809d2fde806ec47548e3ecce9a61753c28294e8ccf9fb4f1`.

The serial selected provider driver patch
`365ad9d729a9ea56044de33b4f2e23407b3bc1d4e0a4457ded7d50d07db4d1e3`
and native receiver composition patch
`a70b7116fe7f25bf0a336ba05a4c5b03c8f995b7ddbc9565de3ec6d2a4c747d1`
are integrated. Their exact isolated validation passed 93 and 63 checks.
They exercise actual local SQLite, Unix subprocesses, stopped receipt custody
and read-only acknowledgement verification with substituted installed role
qualification. The rootless protected listener source passed 37 joined checks.
Installed launch and provider lifecycle qualification remain required.

The corrected actual paired fixture `edfc6b4fb640` passed. The provider used
actual NFSv4.2 over TCP for each approved share. It created a distinct owned
child under each export, drained and unmounted the parent control binding,
mounted the exact new child as the archive root, initialized the empty root,
validated all 11 checks, then drained and ordinarily unmounted that child.
The host observed `rw hard nosuid nodev noexec`, server `192.168.10.4`, client
`192.168.10.90` and `nconnect=4` on each serial child mount. Reuse of the
kernel mount/device identifiers after absence did not imply a physical alias.
Both exports remain in the single protected `nas-lab-tank-test-shared`
capacity domain. The exact child names, archive UUIDs, source digests,
permissions, bindings and bounded write/name reservations are retained in the
independent evidence and interruption handoff.

Host-local verification joined the actual controller and 14 effect cohorts,
validated all 14 dispatched steps against fresh protected PID1/executor mounts,
and confirmed both exports absent, all 15 process identities gone, all 14
cohorts removed, and the exact original fixture FLOCK acquired and released.
Independent digest `28aa86e32950e36e96348144e1972bbda3a9fba95836d220af33b924d532c8e7`
and native terminal result
`04540686a594bc63ec962027a082dd0c1f91063837bb9939183a7417564744f8`
support the fixture result. A subsequent actual product cold preflight
returned `HFMNT002` on both managed roots after drain and skipped sentinel and
writable probes. Both initialized children remain inventoried owned fixtures
for qualification. Neither export nor unrelated contents were cleaned.

The wrong-sentinel follow-up source packet
`17d4f50721619051ce527ae0e88c288fa4c01edcb70da26eee79ddd08a317790`
passed 117 joined local cases with explicit simulated mounted metadata. It
uses the same held validation worker. The normal positive observation and the
separate mismatch refusal remain distinct. The browser audit accepted the
reviewed preflight source pin after regenerating only the contract IR
`source_digest`. The Python export and all 300 generated transport definitions
checked cleanly. Actual wrong-sentinel and server-read-only-export checks
remain separate requirements. The paired fixture does not qualify an installed
native or rootless selected profile.

The independent verifier exited zero for the actual wrong-sentinel fixture
`0bcc987ca4cb`, protected invocation `fc3b08cd233b4fda85507312da17a3d5`.
The 34-file native source capture
`183f3a689d5d6cf2b85b63318571b8f480b69925c4b58c82cc2d61f996508376`
and application artifact
`4b222efbf3c3d7a97056ba7e9ec64163a96a0721502e6d2de2d4fdda7b9caad7`
ran separate positive and mismatched-UUID checks on each owned NFS child.
The validated records returned `HFMNT007`, preserved exact sentinel bytes, and
skipped directory writability, hardlink, directory rename and reference
replacement probes on both mismatches. The 14 dispatches finished, all 15
recorded process identities stopped and all 14 cohorts were absent. Fresh
host and observer mount tables showed absence, and the verifier independently
acquired and closed the original FLOCK. The two fresh initialized children
remain inventoried owned fixtures. The native result digest is
`4769cf970b5952cffe6f773ef5d04a67ab2c34264a1941da4d14ab6eb1f4a222`,
the independent result digest is
`c275fd6a2782f78113636e164f3e94f8c194b1be8d06555e78cec65769db477a`,
and the scoped journal digest is
`3dbb525cc7dea585b3f991665a3a4ee5c43a8e31750739fdb944570c0e23c676`.
The exact commands, children, archive IDs and refusal captures are in the
external handoff. Both provisioned exports demonstrated server writes. The
server-side read-only drill needs a separately approved read-only test export
for this client. Client-only mount restrictions do not establish that result.

The joined managed unmount patch
`32d2e129291b1671115b8c093c8663ebf98caf69abd6b7f6ce8085e98d926fb7`
passed 238 isolated tests, including local SQLite terminal outcome and
acknowledgement, exact stopped fences and retained ownership. The rootless
registration projection patch
`5bcb2e6db7018cd77a0e9c6299ee7c5c07d2a8a0e71bc76393b1`
passed 481 isolated tests with actual local descriptors and simulated Podman
mount tables. The native launch input patch
`4cb0594f71b44e86d97633359ccbc1c959564d0eb79ebb39b05c05c8f9ab0cc8`
adds socket-bound peer identity for the exact selected registration and a
separate protected fixture journal leaf. Its initial scope passed 103 local
tests. Each packet is integrated into Main. An installed test needs the
approved empty-group fixture service principal, enforcing MAC labels and
exact captured launcher and fixture policy. Rootless testing also needs the
qualified lock donor and live container projection. These local checks leave
the installed API and provider acceptance procedures open.

The earlier frozen source manifest
`b8a2b9520c653cdff4fbe8db9d930c4f8898abb82f0322defd193ed478b6db91`
finished the strict checkpoint with exit one and zero source drift. Pytest
reported 17,716 passed, 56 failed, 56 errors and 52 deselected. The exact log
digest is `65cc3ba5828e68b5e029623fe7be24086e3af6cb9a9ad003c00b4ac7909107b1`.
The user service inherited an effective process capability in the test path
that made the real capless transport check refuse it. The same frozen focused
transport suite passed from a clean interactive process. The exact
registration capability checks remain in force. The new owned pilot drops
only its own capability sets before starting the tests. Its first launch
confirmed all four sets were zero and failed because `uv` was absent from the
user unit PATH. The second pilot pinned the local executable and passed 36
checks. It reproduced the legacy event assertion because `INVOCATION_ID`
selected a systemd priority prefix on the expected plain stderr lines. The
third pilot removed that variable from the test command only and passed all
40 selected checks. Its log digest is
`9c0caef0b5e2c725610430b46a253d27b2df84c96905d8a25971d6aaa6bd64bd`.
Neither service hardening nor application event behavior changed. Keep the
full checkpoint failure pending a new strict run on the joined source.

The joined rootless test-only type correction
`f64b001e7e4d1210603fcdd1c50b63ea541a1484749f21a3ff1a7c5f229e4acc`
uses a real bounded budget and the exact fixture interfaces. The isolated
rootless test suite passed 20 cases and whole-tree Pyrefly reported zero
errors after integration. The selected REST lifecycle changes gate provider
admission on local live authority and preserve ordinary target reads and
response shapes. Their audited pins were reviewed in `api.app` and
`api.storage_targets`. Only the browser IR source digest changed, from
`0b0e025d27213d640fbc9b39ec23a697422bbedcf4e20abd77785a818562f937` to
`d425a1fd32b6a36777d1892f23fff94c545c1fe1964a8c7d5c9b3df71fd18a21`.
The authoritative export and all 300 generated types checked cleanly.

The joined local provider run passed 174 cases across the native issuer and
receiver, REST admission, serial driver, rootless rendering and projection,
managed drain and acknowledgement, transport, journal, and wrong-sentinel
fixture. It used `uv run --locked --extra server --extra mcp pytest -q
--tb=short` with the eleven exact paths in the interruption handoff and a
short owned basetemp. Its log digest is
`fe48b7ab68c71a564a7d3735d38e91ed400efc02ec964324810bf3fe14b3333c`.
The run includes actual local SQLite and Unix process boundaries. Installed
provider identity and lifecycle and live NFS effects are separate checks.

An owned user service started a new strict intermediate checkpoint from
1,992 verified inputs on Git base `23374156a69581782d2a416030df54aee2b20d6d`.
Snapshot manifest
`02f15d19c573fbe2b3481b28f7fc02f777a412608c17e99528f8f171ef2bed08`
is running `scripts/check.sh --require-web --with-build`, invocation
`102a570f16da4117ad94662c310f7695`. The runner applies the focused-verified
test launch corrections, records the selected short temporary paths and
checks the copied sources again at the end. The exact inputs, durable log
and command are in the interruption handoff. The run is in progress and
later executable changes require a fresh checkpoint.

The installed rootless audit records two separate gaps. The projected directory
and Root receiver are covered locally, while the installed API still needs an
authenticated donor for the independently pinned broker generation and a
coordinated helper exchange. Operation-time authority still requires the
rootless counterpart to the existing native inspections. The audit exercised
418 local cases on 29 pinned input files. Its first run preserved three
fixture failures at the Unix socket length guard. A shorter owned test path
passed with the guard unchanged. The dependency and command audit digest is
`82cd3cc0ac07fc3c410b13f554dfc02d322a3137bce5fb22c866de0f818e3698`.
Actual installed Podman and rootless provider checks remain open. The human
Storage targets guide now links the capability check to its operator
qualification procedure.

The isolated environment audit reproduced the legacy event failures on the
frozen source with `INVOCATION_ID` present. The four checks passed with a clean
environment and with `JOURNAL_STREAM` set by itself. Independently injecting
the two exact earlier transport capability refusals reproduced the subsequent
unclosed-pipe warnings. Patch
`c158171e1c016dee68e8c72a2ca614d60661cdf2bc0c5b0b8a8093dcb433c331`
integrates test-only owned child cleanup on both setup paths. The injected
refusals still propagated, both children stopped, all six pipes closed and no
resource warnings remained. The current transport and list regression scope
passed 17 tests. The older frozen gate and successful pilot evidence are
retained independently.

The joined selection and observation fix from patch
`3fa4e7fd9f6ecfe5f0c501c249461ce4972b1a78c7e45901966e1233e76c63ac`
permits a retry only after a no-egress SQL refusal and a fresh selected view
of the exact queued request with no durable claim or offered checkpoint. A
real competing worker defers selection, and uncertain custody remains held.
The native receiver also reports an active ordinary unmount as running.
The initial twelve checks passed, including real SQLite rollback, a competing
job worker process and retained foreign ownership. The frozen intermediate run
predates this fix. The two focused browser wire test files passed 2,991 cases.

The broader selection/observation scope passed 67 tests. A second packet
`44c6b10fe394497153820f98b8beb04fa1ca6d0180b0d227c26143c65812f715`
keeps unsupported unclaimed requests queued after a mode change and lets the
same serial reader select compatible work on another target. Per-target order
and the global active-claim fence remain in force. Its twelve focused SQLite
checks passed. The joined queue, original-claim, receiver and transport checks
passed 32 cases. The MCP and v1 client compatibility run passed 130 cases,
including the fixed fourteen-tool read-only transport surface. Exact commands
and logs are in the interruption handoff.

The focused storage SQL and recovery run passed 100 tests using local SQLite
and owned processes. It covered the storage migration, original checkpoint,
operation state, storage REST resources, database backup, restore and restore
boundaries. The log digest is
`78c778eb1fb43fb0f15273f435c3489653d73d02f94ea779448849980bfd2ca5`.

The actual paired fixture requires each binding's terminal physical absence
before admitting the next. Its actual pass establishes each export's binding,
write checks and negative refusals separately. Coexistence of two managed
mounts through the installed selected provider, including one target remaining
usable after the other drains, remains to be qualified. The paused native
issuer fixture uses Unix-only bearer access and the installed administrator
journey still needs the supported protected administrative profile.
The coexistence audit preserves exact prerequisites and an ordered drain and
failure drill, with nine local checks. Its digest is
`d1cbc59ee4ecc9e3e5fbdffdb250ec965cb6714f1fd6e7449de4a49c31400f2c`.

The native provider readiness packet
`f9e6b33410fc4ccf6bb7a2731ce447752b9ceb42bf812617307d91985c91b00f`
is integrated. Initial protected selection and ownership still run before
readiness. The optional provider connection uses one retained thread. REST
reads and the selected SQLite owner stay usable while the peer is unavailable.
Shutdown stops admission and joins the registration thread and provider drain
before closing original owners. The 73 local checks passed along with two
focused startup/shutdown cases. A joined Main scope passed 124 API, authority
startup, serial driver and REST security cases, log digest
`12d199f9395c93cd9cbf5ceba83f00f3347cee3673ba6257271b9d46f4feb5ac`.
The audited REST changes preserve wire shapes with browser IR digest
`6c25629335968d92f07b5c8978e6395ee321044a24b660334085a5105aa1f2b9`.
The native fixture still needs the independently approved installed principal
and policy, and the frozen checkpoint predates this packet.

The failed-first-realization audit covered 13 local checks. After validation
refuses a captured mount, the original scope retains its exact fences, mount
reservation and lock. A later ordinary unmount needs the physical identity
that a failed realization deliberately cannot publish. A rejection before
capture needs its own post-dispatch fence and exact kernel attribution of the
new mount. The audit preserves these prerequisites for a bounded reconciliation
and the supported test order. Its digest is
`feb68fa181c6f812c878a6fddb61274f11eec74d2afc5becf11aa59c7b991b24`.
Until those prerequisites are established, preserve the held owner. The
existing wrong-sentinel operator fixture evidence stays valid for its scope.

The ordinary unmount refusal packet
`8652f85f0183e05889441792f4dcadb23e7ff484eac1148e3af83d31ea2928e1`
is integrated. It closes only an original unmount operation proven to have
stopped before release, with all output streams closed, the original cohort
fenced, no possible-effect journal event and a freshly verified unchanged
mount and manager. The selected SQL refusal and exact durable acknowledgement
retire that operation's receipts and lease while retaining the original
mounted manager. The isolated suite passed 63 cases and two additional SQLite
guards. The clean log digest is
`3428d022d1ed96aea4f6744838cc323a96cef890b3fa9c442d18cb23619345c0`.
Decision 180 and the invariant record now describe the same refusal boundary.
Actual installed ordinary unmount and possible-effect reconciliation remain
separate checks.

The joined managed-unmount, journal-tail and SQLite checks passed 79 cases,
log digest `1c0c56fe373942b5c37c19983cf57c57a0aaa7a497f07ed82204c41ca7026c62`.
The first invocation named a nonexistent standalone ACK test and ran no
tests. The corrected invocation includes the stopped-intake suite. Browser
ESLint, Prettier and TypeScript checks passed separately on Main.

The frozen `02f15d19c573` strict checkpoint exposed an outdated mocked
host executor response. The exact frozen first failure reproduced locally:
the fixture supplied only command arguments where the helper now supplies
the arguments and the optional provider projection. The first-failure log
digest is `bee2213c291853c7906b3bae65b2b9e9e630f6df43959522ed48625c48ee2399`.
The test-only correction
`2b49da0f93e7df81b3a2cadc3e7fde3245054a38476def769956004dd3e7270b`
supplies the pair for the fixture with no projected provider. The isolated host
suite passed 437 cases and the corrected joined Main scope passed 267. The
immutable checkpoint ended with exit one and zero source drift. All 88
failures were in that module, with 17,890 other passes and 52 deselections.
The complete log digest is
`b62cab648e4e65ad5ac922a6ae423ec75ccad5748277afd0f463270554dfbff0`.

The selected native unmount capability patch
`3beddf2b355681bc837bdf4605d2512dcf1d0cb9aa67c64c9e6407c81f69b000`
is integrated. It adds one scoped authenticated readiness observation at the
existing private receiver. The receiver verifies the pinned program and
ordinary runtime. The driver checks fresh evidence at admission and before
the first claim. Baseline readiness works with earlier peers. Current claims
stay with their original observation and acknowledgement if the capability
expires. The isolated local protocol, SQLite and REST run passed 50 cases,
log digest `a5bd9a77f41658ca09b5fc02d467ffa3bab0b7ada96c44bbd8fb6d47557398ee`.
Installed native composition still requires its exact approved launch.

The first broader join passed 94 cases and exposed three TCP fixture errors.
The fixture manually constructed a driver without the process identity and
initial unmount capability expiry from its normal constructor. Its setup now
includes both fields and checks that baseline readiness refuses unmount while
SQL validation admission still returns `202`. The failed join log digest is
`17b3ab1267771d7f29394075f820bfe9e432298e9ceec37a67b143d957246bd8`.
The corrected scope passed all 97 checks, log digest
`eaa096c417f463ea28a978a70ded311889724cd17961a80c65284d8b60562ca4`.

The next strict source checkpoint froze 1,992 verified inputs under manifest
`6496e85376aaf19e8735d43fe6779aebb1c97db48da4ffeeef94ef32035f8f95`.
It includes both test-only fixture corrections and the selected native unmount
join. It started after the earlier checkpoint reached its terminal result,
with more than 12 GiB free in the owned test filesystem. The exact strict
command ran under invocation `a5b648db808f4899b2573137ea624141`.
It passed source and documentation checks and selected 17,987 Python cases.
The interruption handoff retains its inputs and terminal log.

That invocation passed all 17,987 Python tests, with 52 deselections, then the
wheel build, isolated profiles, web static checks, unit/component suites, the
build, 16 browser smoke tests and the zoom check. The real API read fixture
stopped at the pinned Chromium check because its environment requires the
cache at the exact checkout-relative path. Exit one retained zero source drift
and the complete log digest
`c9b101d912bd1c1e1cd21caa8b39d0d955a446d56fd67400701bf29146308fd3`.
A repository-local cache alias to the already approved pinned Chromium assets
fixed the fixture prerequisite. The direct real API browser rerun on the same
frozen source passed both URL prefixes with clean API/browser shutdown. The
separate passing result digest is
`f0873756cd95ac40d5c8b6a2329cc2a574c1c56674b43634ad482d0718750783`.
The failed attempt and separate passing rerun are retained.

The strict replay ran from 1,992 frozen inputs under manifest
`9100cf6b97d8c83940084007a262a1e1f50561face4a308f6772b8ddcde2fed3` and
invocation `3a3c3d2c6ca54adf95883993855458df`. Only the two existing task
handoff documents changed between its inputs and the preceding checkpoint.
The approved Chromium, headless shell and ffmpeg bytes were verified at the
checkout-relative cache before launch. The earlier 88-failure checkpoint's
owned temporary test tree was independently inactive and removed before this
run. Its source, raw log and terminal receipt were preserved. The cleanup
receipt and cache identities are in the interruption handoff.

The durable job reconnect and recovery browser checks also passed separately
on the preceding frozen executable source. Both root and prefixed Caddy/TLS
and SQLite journeys completed for each check and removed their owned runtimes.
The result digests are
`2fd60b3346847ac8db5640389e6d214eb8accdf1c78471cba8bcdafd6a9031d1` and
`82c97b8befea0b112fe617d7eed457e3dc4fa660d4c38a7198da284a9f021021`.
The strict replay passed its own copies of those checks.

The exact `scripts/check.sh --require-web --with-build` replay exited zero in
5,527.43 seconds with no frozen input drift. The 17,987 passing Python cases
had 52 deselections under the default marker selection. The separate build
marker selected and passed 16 checks. The web gate passed the build, 16
Chromium smoke checks, actual zoom, and the five real HTTP/API and Caddy
fixture families. Complete log digest
`82207f0c5e082d6f16968817dfc0a1a41956d529ddc02679990cb2e73515a57b` and
terminal receipt digest
`91c61e39e10000f1803c57c4638d2427ffca7e02073aa198130261e54e3a46e3`
are retained in the interruption handoff. The executable and human contract
inputs matched the frozen source at that checkpoint. The selector and task
notes recorded later evidence and were checked separately. A fresh host mount
table showed both approved test exports absent, and the last owned native
fixture unit was inactive with no running process.

The continued isolation audit exercised two targets through owned TCP and
SQLite at the root and `/management` prefixes. Both cases passed. A retained
uncertain claim on one target preserved the other target's seeded Ready
observation, metadata edit and Library destination edit. The competing
provider claim stayed queued under the global mutation exclusion. File opens,
stat and directory enumeration under payload roots were guarded. The native
readiness and initial stopped observation used the existing test seams. This
evidence covers local SQL and REST isolation. The separate audit of failed
first realization passed 49 local checks and recorded the exact cleanup
and terminal inventory requirements for a live two-resident test. Exact
commands and receipts are in the interruption handoff.

The follow-up SQLite probe committed a scoped absence fact with the failed
result and allowed the existing inventory consumer to claim later work.
All four cases passed, including atomic rollback on mismatched custody
inputs and a continued hold for an ordinary failure. The probe keeps the
historical target and failure. It substitutes terminal proof inputs and
uses a scratch table. The protected continuation, typed stopped report,
journal verification and migration remain open. The separate fixture-only
patch restores the intended ordinary and revalidation outcome coverage.
Nine focused checks passed with that patch in scratch. Design digest
`68856ca573d98ccd48d78d07970e3619c9dfde24c38eeb8f4712428b77cd7204`.
An append-only DDL rehearsal used the actual migration engine and an owned
SQLite backup. It preserved the first 15 checksums and original adoption,
rolled back a pre-commit fault, and confirmed that the older schema verifier
refused the prospective newer database. The result digest is
`8c781eee33388ad07fe9dfcfc206f48a725a546df53731db6b8eed95473bd37c`.
The candidate DDL is scratch-only and no selected upgrade was exercised.

An owned three-process rootless rehearsal joined a real selected SQLite/API
owner, existing authenticated helper exchange and rootless receiver. The
helper's original pidfd and both received FLOCK descriptions matched their
originals. The broker held both locks after API exit and released them on
verified close. The rehearsal used a fixture signal to queue the bridge
before the API's ordinary status exchange, and local substitutions for the
installed peer and projection. The normal API and helper still need a
protected startup contract for the projected broker identity and exchange
ordering. Rootless operation-time authority also remains open. Reproduction
and the first failed attempt are in the interruption handoff. Handoff digest
`7c9ec2bcf1fdbe06a6003fe94a0ad20885940bbaac2c1302d67c86943f9192c0`.

The installed-native issuer now enforces the existing launch contract in
source. It refuses a nonempty approved supplementary group vector before
pinning the process and checks `ProtectProc=invisible` and `ProcSubset=all`
inside the direct launcher's manager invocation. The retained witness still
validates the actual process groups. The joined Main run passed 102 focused
tests, including refusal on a different proc presentation or changed
invocation. Log digest
`bfa7776c6cd57a519be0ef731b7aa7bc78d5af18574dcd6202d97bfa08769671`.
The full strict source rerun is active on the 1,992-input snapshot
`1b641c10dee0976c2bea436018a879be7b287949414f23d1289c34dfdbb9792c`,
prepared against `149a3d9`. Its command, transient unit and source manifest
are in the interruption handoff. A fresh inert capsule built offline from
the same frozen source. Its relocated interpreter imported the unchanged
launcher and exact current issuer sources, then joined with confirmed pidfd
exit. Capsule digest
`77a485c5d4f40afde44a12434c23931077719ee52fc7439026a4e88c0c40b982`.
The installed principal, protected capture and direct service launch require
independent approval. The build and proof commands and two preserved
import-harness adjustment attempts are in the interruption handoff.

The production UI build passed the owned loopback Caddy/TLS and real SQLite
database workflow. Six journeys passed at the root and `/management` paths,
including reopen and restore-held states. The script confirmed that its short
owned runtime was removed. The build manifest digest is
`6e3ba9b295671c3092fd2ddf8e12010aee136acd458d35d06afe0fae0efc9626`, and the
result digest is `cdd60635df13074662d282adebcb967fd23996dfddc3aa95cf131db7d2ae37d2`.
This is source/owned browser validation. Installed storage target selection
and live provider acceptance remain open.

The separate owned indexed UI drill passed both URL prefixes using the same
built artifact. Its Caddy/TLS and SQLite result digest is
`743b373b0c95400d7a27ffcafc1f112ef97d08caf318d09877661a66a88dee65`.
The runner removed its owned short runtime at closure. This preserves the
indexed read profile's evidence separately from installed provider checks.

The focused CLI read, write and durable-job functional run passed 81 cases,
log digest `01423e8d81282429fa26ba4729610a5431dbf18cde5a5bddf1225b10e92ab247`.
From the latest frozen source, `uv build` and the locked isolated installation
checks passed for the base, REST and REST-plus-MCP wheel profiles. The wheel
digest is `b23bda21c43c35f1d8d74aed82b1ce448b67584527ca0b973af2c3fc51c76f7c`.
The separate checked artifacts and installation log are retained in the
interruption handoff before another gate build replaces the generated output.

The server-read-only drill audit passed 18 local profile and preflight cases.
An approved existing read-only archive needs a typed confined probe that joins
the retained control mount, checks its expected UUID, and retains the observed
native error from one bounded operation on the owned health directory. It can
reuse the control-only provider's existing mount and independent drain proof.
An actual run requires applicable NFS server policy for the exact client and
mapped identity, plus an approved source and probe role. The design and local
evidence digest is
`87c46209fbb389300dba31fa5ce56e432c0fc6b1754f7be321a004999bab2ecc`.

The isolated prototype exercised the exact borrowed health directory descriptor
under actual local Landlock and seccomp. Its unprivileged child created and
removed only the reserved empty directory, preserved the sentinel and sibling
entry, and retained the original FLOCK. All 36 local cases passed. Error cases
including `EROFS` used explicit injection. The protected standalone control
borrower and durable terminal join remain prerequisites for live use. The
isolated packet digest is
`c1920745403931826e53f49e3d184a08c5855a6e19f32e02f292ed465891ac11`.

A separate scratch packet bound the raw probe result to the exact capture,
admission, approved launch, sentinel, reserved name and worker identity. The
parent accepted the frame after actual worker join, pidfd exit and EOF. All
29 checks passed using owned local process and filesystem fixtures. `EROFS`
was injected and the protected borrower and durable terminal fence remain
required. The packet is unapplied. Its handoff digest is
`9113827ae0a0303a423457f4758698b4ff352767d786c69375d51b46d9d77b32`.

### Fresh-session checkpoint, 2026-11-18

`main` is at `149a3d97d7e808c2c6c4492311f77bb1d81eb770`. The native issuer
correction and the prospective model assignments remain in the working tree.
The detached strict gate unit `hfcache-stage3-check-1b641c10dee0.service`
is running on the exact frozen executable inputs. Its log is
`/home/tyler/s3g.LUH20DZG/check.log`. Read its terminal receipt before
restarting the gate or committing the correction. The selector and task
record include later handoff updates.

The isolated first-realization journal candidate verifies the original
refusal, exact cleanup event chain and the existing ACK envelope through
journal reopen. Its final smoke and import-boundary checks passed. Rerun
the combined suite against the exact candidate before considering integration.
The journal proof remains separate from the protected effect producer and
selected SQL publication. Handoff digest
`3921de3fc25f2ec9e620355995a80399b0ae5b8efde97ca29508bad00a4ef75c`.

The rootless rendezvous candidate remains isolated. An owned socket probe
distinguished a second live sender on an inherited connection using the
kernel's per-message pidfd, even when the connection credentials and frame
bytes matched. The proposed protected ordering and exact command are in
the interruption handoff. The server-read-only result also refused the
existing incompatible fixture publishers and fence roles in an owned local
probe. A dedicated protected borrower and durable fence are still required.

The fresh mount table check found neither test export mounted and the last
owned native fixture unit was inactive with no main process. Both live
exports previously passed serial writable validation and wrong-sentinel
refusal. The installed native and rootless profiles, two-resident live
isolation and independently approved server-read-only case remain open.
The prospective model assignments apply to the resumed work. STG-003 stays
selected, and the later packages stay queued.

## Completion evidence

### Production reader continuity

On November 24 the authorized writer upgrade selected 0.3.12 with the
original archive UUID and a verified local authority backup. The original
NFS mount returned to its original read-write options after a 64.97-second
host-side read-only window. The first stock API cohort transferred its two
original locks and retired normally. The second transferred both locks
and served the independent TLS reader under enforcing SELinux.

All 695 saved current-reference, retained-revision and manifest responses
matched. The indexed inventory contained 165 current model repositories,
265 retained model publications and zero current or retained datasets.
The single previously sampled model's eight files (1,030,096 bytes)
matched its installed reader identities and manifest. This comparison
used the saved physical hash evidence. The CLI and all 18 historical
operation identities also passed. The first parallel metadata scan timed
out during inventory. A serial retry completed with 713 fresh request IDs.
The writer return receipt is
`b4fddb328db36099d394898eac96556f7b81dc6baa02fdd8c8598795a8f73a9a`.
The sample-to-installed-reader comparison is
`dc4ba95bcfb00950e026083d5bbbdb5abee4c7faeb95d38fc516185bffee2805`.

### Stock writer qualification

On November 24 the isolated CentOS client `stock12-696b79c5` ran the
installed 0.3.12 release from commit `a8c6208d`, tree `09177f66`. The
wheel SHA-256 starts with `b57421e5452c0659` and the OCI configuration
digest starts with `cce5604c7ddb26ab`. The private NFS server exported a
new empty filesystem at `198.51.100.1:/stock12`. SELinux was enforcing.
These two guests ran on the writer and had their own network and disks.

The stock guarded helper authenticated the original read-only mount and
absent authority marker. A reader reached capabilities, version and archive
inspection over TLS. A different Basic-authenticated operator reached the
built UI and host status. After ordinary shutdown, the commissioned
archive had UUID `2bea67c3-e1ba-4bc9-96ea-f73ac70d71df` and initialization
operation `20087d85ce6e1dc8abc938dbb509d222`. The installed maintenance
program inventoried and froze its original sources, prepared the selected
database under the service UID and published schema 18 with a whole database
backup. The selected generation was `8540da7f541d45a9b405a5eb512008c2`.
SQLite publication receipt SHA-256 begins `38020b143a5e41a5`.

The system manager started the packaged publisher and host helper. The
service account started its packaged API through the user manager. On each
enrollment the independent observer and receiving broker authenticated the
original API. The broker's two descriptor records matched both original
kernel FLOCK records for startup inode `27:1955` and SQL owner
`64515:1632145`. Both enrollments used the same boot, protected selection
and original lock objects.

| Installed observation | First enrollment | Second enrollment |
| --- | --- | --- |
| One-shot grant | `8c14244634b73b35dfcf4d94af58a550` | `9b194a740cb3d546dd60986c21ff6df0` |
| Original API / broker PID | 12380 / 11967 | 14251 / 14058 |
| Descriptor and kernel observation SHA-256 prefix | `a613efd44dce7415` | `45f87efd5a223327` |
| Ordinary retirement SHA-256 prefix | `476f4b6bf13fc1ce` | `5c3f4e40044e9b68` |

After each original owner exited, the receiver and publisher acknowledged
retirement and the original actors and cgroups drained. The release checks
observed no remaining kernel FLOCKs on those two inodes. The fresh second
grant preserved the first spent grant. Across both enrollments the independent TLS reader
reached the original operation by ID with its successful result, the
archive, Library, capabilities and version. The Basic operator reached the
built UI and rootless host status with all six privileged permissions
disabled. On the second enrollment the operator also read the v3 storage
profile, targets, original target detail and Library entries. The original
was enabled and default. The stock profile reported provider operations
unavailable. The installed native profile exercised those operations.

After both ordinary retirements seven application and guard units were
inactive, there were no remaining containers, and both guest kernels shut
down normally. The 40-file evidence index is
`f5b63ca0a4f792539f242d87ab11a4d29b124e4cd4ce096d2a60e61f86d7b650`.
Its operator handoff identifies the original commands, source manifests,
receipts, failed attempts, and three verified cold disk images.

The 0.3.11 trial ended with a failed registration after its frozen Hub
configuration rejected the launcher-supplied secret. Its guarded launch
also returned HTTP 502. The 0.3.12 guarded client received HTTP 200 on the
same routes. Its documented local credential preflight passed before the
disposable authority was frozen. On the 0.3.12 guest the preceding
commissioning unit changed metadata in its disposable Podman image store.
The original graph and secret identities were retained and the verified
images were reimported before the installed checks. Both unsuccessful
0.3.11 and earlier 0.3.12 source gate attempts retain their own receipts.

The November 21 native failure drill kept both provisioned writable NAS
targets mounted in one capacity domain. The November 19 direct read-only
check received `EROFS` (errno 30) from the provisioned nested export on
the writer's client-rw mount. The guarded directory creation left its
reserved name absent. The 0.3.12 source comparison matched
8/8 direct read-only inputs, 18/18 admission and effect inputs, 2/2
initialization inputs, 23/25 paired inputs and 85/89 broader broker inputs.
All 15 packaged native effect and Library modules matched the reference
release. The shared guard, bootstrap, launcher and owner-registration
differences are itemized in the comparison receipt, SHA-256
`c740df00665c99ccc59224260f7309727acbdab0e23d7997d634f5fe0cb9eb7b`.

On 0.3.10 the installed wheel rolled back a failed SQLite migration,
retried with the original lock, refused an older reader with HFAPI023 and
restored into `restore_hold`. Packaged reads covered model and dataset
references and manifests, the API-backed CLI and all fourteen MCP tools.
The retained receipts begin `64518ec6ebe7cb40` and `7b9220927ccda563`.

A separate client on the lab network received ENOENT for the test child
before enrollment. Its original receipt begins `f60c2cb0425da640`.
Production 0.3.10 had a separate failed registration. Its stopped authority
comparison retained 165 current models, 265 immutable publication
identities and 11,964 manifest file entries. It contained no indexed
dataset. The writer retired both original processes and preserved the
expired grant and socket inodes. An independent process then acquired and
released all three original locks. The selected database, WAL, SHM and
both legacy stores matched their stopped fingerprints. The failed
registration remains indeterminate. The cold postcheck SHA-256 is
`307318425c1fc506fa255e909a4bcec1dbee074032d584b5eb5ffacc6f793bab`.
Production release selection and public reader verification have a separate
site handoff.

The human [Storage targets](../../../storage-targets.md) guide covers the
register, test, select and disable workflow. This package created the
[provider reference](../../../storage-provider.md), [native program
procedure](../../../native-provider-programs.md) and [stock registration
procedure](../../../stock-rootless-registration.md). It updated the API,
CLI, configuration, containers, database authority and operations,
deployment, development, host administration, invariants, jobs, schemas,
scripts, security, server and storage requirements. ADRs 175–182 and
amendments to 127, 152, 172 and 173 record the design. All earlier human
pages and execution records were retained.

### November 22 native qualification and stock release

Installed native release `811d776e` (tree `4059d904`) exercised both
writable exports in one capacity domain. N10 validated the original archive,
initialized one confirmed new child, validated it and ordinarily unmounted it.
Its four operations have four applied stopped acknowledgements in SQLite.
With both mounts resident in case `0e52d6e8284a`, the other target's sentinel
mismatch was recorded as `HFMNT007` while the healthy target returned HTTP
200 Ready and the Library edit and readback advanced from version 1 to 2.
Both ordinary withdrawals, healthy revalidation, all three applied stopped
acknowledgements and recovery of the four original locks were observed.
Missing mounts returned `HFMNT002` and left both local underlays empty.

On the separately provisioned read-only export, a client-`rw` NFSv4.2 mount
returned `EROFS` to the confined provider's one exclusive `mkdirat`. The
name was absent before and after. The executor drained and the mount withdrew
ordinarily. This probe ran directly on the export root before Library admission.
The separate optional portable-child procedure requires an installed child.

The strict release gate on `bd3159da` (tree `794d9e96`) passed all 28 steps,
including 18,959 default tests and 16 installed-wheel tests. It used
`scripts/check.sh --require-web --with-build` on 2,101 unchanged inputs.
The selected 0.3.7 writer retained the database generation, marker and original
lock inodes. Its read-only window verified one production model's eight files
against its manifest (1,030,096 bytes). The inventory contained no datasets.

The first 0.3.7 stock API attempt established the protected registration
binding, then exited before transferring its owner locks. The original API
could not open the administrator credential directory for reading. The
companion also received `EACCES` while inspecting an overlay ancestor of
the projected registration directory. The original manager and receiver
exited, both locks were vacant, and the helper stopped normally. The expired
grant, stopped API container and original archive were preserved. Stock
registration still requires a successful installed transfer and retirement.

### November 23 installed stock API and procfs observation

All 28 steps of `scripts/check.sh --require-web --with-build` passed on
`bbdd8d4f` (tree `ab259a37`). The run covered 18,961 default Python tests,
16 installed-wheel tests, 4,676 web unit cases and 5,062 combined web cases.
The 2,101 source inputs stayed fixed. The installed compatible upgrade
selected `0.3.8-manual-writer` on the existing SQLite generation. The writer
restored the original NFS mount (ID 352) to read-write after its read-only
window. The installed API started and the kernel recorded it holding both
original FLOCKs. Public HTTPS remained closed during enrollment.

The original observer refused before the publisher's first descriptor offer
to the broker. PID 1 recorded ordinary exits for the publisher and receiver.
No broker acknowledgement was observed. The original publisher and witness
saw different inode numbers for `/proc/1` in their audit records. On the
same writer and original API, a retained hardened service's procfs and the
host procfs resolved all eight canonical process names to different inode
identities. For `stat` those were `73:21977602` and `23:21976527`. The
observer had required the descriptor opened in one view to match the
inode numbered in the other. The installed process, original locks,
scope of this comparison and failed attempt are recorded in the external
handoff. The original API and helper then stopped normally. All original
locks were vacant, the expired grant was preserved and the pending policy
restored. Retirement of a broker that received the locks still requires a
successful transfer. The public reader remains closed.

A separate read-only comparison of the stopped SQLite database included
its WAL. The selected identity, execution ID, claim epoch and schema matched
the original backup. The current database contains 265 catalog publications,
11,964 manifest-file rows and 9,008 report entries. Across all 114 tables,
25 logical digests differed from the original migration image. Both states
were retained. Compatible release selection now needs a verified backup of
the current whole database as well as the original migration lineage.

### November 23 selected database backup and installed custody timeout

All 28 steps of `scripts/check.sh --require-web --with-build` passed on
`ac967395` (tree `7fcd0172`). The run covered 18,988 default Python tests,
16 installed-wheel tests and the built browser workflows. The installed
0.3.9 upgrade sealed and verified a fresh complete backup of the selected
database. Its logical digest matched the independent stopped measurement
across all 114 tables. The original migration image, selected marker and
database stayed in place. After the read-only maintenance window the writer
restored the original NFS attachment to read-write.

In the first 0.3.9 cohort the observer verified the API's process files
across both procfs mounts. The publisher sent the grant, API pidfd and
two path descriptors to the receiver. After the API connected, the receiver
timed out waiting for the helper to return the authenticated API pidfd. The
helper reached its export 2.11 seconds after the receiver reported timeout.
The receiver could therefore never send the qualified response required
for the API to donate its locked file descriptions. The original API held
both kernel FLOCKs. The publisher entered its reconciliation hold. This
attempt supplied neither successful stock registration nor a retirement
acknowledgement. Public HTTPS remained closed.

The existing read-only credential on that same API's Unix socket returned
the original current reference, full-SHA reference and complete manifest
for `Qwen/Qwen3-0.6B`. The revision `c1899de2` retained publication
`e68bc81809464a0f97cdbf6fe91b5097`. Each response matched its saved
pre-upgrade metadata. Full public inventory continuity remains a separate
installed check.

The 0.3.10 repair separates helper authentication from the short lock
transfer. It also adds an authenticated refusal when the receiver has
closed intake before authorizing the transfer and the observer can still
identify both FLOCKs on the original API. The broker retains the existing
exit check for a known refused pair it already received. Local process
checks exercised these branches with Unix sockets, pidfds and actual
FLOCKs. The first normal installed registration and retirement, second
registration, and public reader acceptance remain open.

The first 0.3.10 gate on `a58ec805` exposed an import failure in the
native release. The platform Python launcher refused `hfcache.host_protocol`
when loading the approved native registration module. Running the release
test directly reproduced the failure. The corrected source imports the
helper's timing constants only in the rootless paths, preserving the native
module allowlist. The failing candidate was never selected.

### Earlier checkpoints

On November 18 the constrained native provider mounted each previously owned
child of the two approved exports in sequence. The held root descriptors and
both kernel mount views identified NFSv4.2 over TCP at 192.168.10.4:2049.
The server reported filesystem ID pairs `1113f0dc00692621:0` and
`b12632d40059d62e:0` respectively. Both mounts used device 0:114 and mount
ID 850 at different times. An independent postcheck verified both normal
unmounts and acquisition of the original fixture lock after executor drain.
Both targets use capacity domain `nas-lab-tank-test-shared`. This measurement
wrote no archive files. Its postcheck SHA-256 is
`95646f1ccb517e70b351b273ec839129c83ae370a5c4793308c50977dbd4ae6e`.

Separately, a selected SQLite/API process acknowledged a subsequent successful
validation of the original target without creating a second original checkpoint.
The native broker held the original archive lock through acknowledgement and
two reconnect reads. The kernel process and lock observations were real. NFS,
manager and delegated-cgroup observations were fixture data. The complete
validation receipt is `d04c807714dfe0fba20d965a040401f403f3ad11a3fc96816b9c97c0e190c43f`.

The locally validated source checkpoint and its exact commands are recorded
above and in the interruption handoff. Task completion remains blocked by
the listed live checks. STG-004 stays queued. The operator delegated selection of the disposable installed profiles. Both
supplied exports are authorized and accepted writes in the serial validation.
The read-only test still needs an applicable server policy for the selected
client and identity. Any additional export, NAS or writer-host security change,
production deployment, publication or schedule activation needs separate scope.

The disposable native writer API selected schema 17 on local XFS and bound
the existing original and wrong-sentinel target through authenticated HTTP.
With both test mounts absent, both validation requests returned HTTP 503
and `HFAPI023`. The database retained zero provider operations and zero
physical identity records. The API exited and an independent process
acquired all three fixture locks. The HTTP evidence has SHA-256
`5f07e47918570e1079334463e7fd0871ce36ce6042dddcd5d425934be1f8001e`.

In a separate enforcing rootless guest, the configured API selected a
schema-17 Library and its two approved bindings. Both original lock
descriptions stayed held after the API exited and became available when
the receiving broker retired. The exchange used fixture helper and broker
launchers. The receipt has SHA-256
`530b3c2fa0f512e9a519801c55993499f241c3bacfbfe8c35b6c6fcc08d02a81`.
The stock launcher exited 20 before Podman because its required NFS mount
was absent. Its receipt has SHA-256
`0f42794e0fa0cbaf311b6035c16b5b97b7093aa90b1d6cb53a85e51cecb2d25c`.

The proposed native broker also refused its effective capability set in
the disconnected installed profile, before launching a child. The unit's
declared capability set and its observed process credentials are recorded in
`f4187f357f1130548c10d6ac26bed122c76b83c806d00d46669d00ca78f87c2c`.
The actual simultaneous failure drill still needs an installed, confined
provider that can launch and drain the selected operation. The server-side
read-only drill needs a server-enforced read-only binding for the test
identity. Both prerequisites remain open.
