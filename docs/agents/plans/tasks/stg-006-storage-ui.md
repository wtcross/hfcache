# STG-006: Add Storage targets and destination selection to the UI

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [STG-005](stg-005-target-qualified-reads.md) |
| Owner | Stage 3 implementation |

## Outcome

Allow straightforward share management and destination choice without presenting mount internals as normal library work.

## Required context

STG-002 through STG-005; web administration/configuration/library/job components and generated wire contracts; documentation-maintenance.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Add an administrator Storage targets view with name, approved NFS server/export, observed status and explicit Test/Adopt or Initialize-new actions as authorized.
2. Use asynchronous provider/job outcomes with clear pending/ready/unavailable feedback; saving a definition must not freeze the browser while NFS is slow.
3. Add one defaulted Storage destination selector to Add/Edit library entry. Show actual retained copies separately and explain that changing intent does not move/delete them.
4. Handle target disable/retire/drain conflicts with one contextual action and preserve accepted job scope. Keep diagnostics and advanced mount/capacity details in disclosures.
5. Preserve accessibility, auth/session fencing, exact numeric status and no hidden mutation on navigation. Do not add tags/categories or replication-policy complexity.

## Acceptance criteria

- A user can register an approved share and direct a model/dataset to it without editing TOML.
- Destination changes have clear non-destructive meaning and no silent copy/delete operation.
- Slow/unavailable targets are understandable without disabling unrelated library use.
- The normal workflow works against the real provider/API, not only mocked form states.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Create/update Storage targets user tasks and web configuration/admin/library guides with matching labels and tested examples. Move low-level mount details into linked operator reference sections.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

## Validation

The following results distinguish focused and source-fixture checks from
installed acceptance. Full procedures are in the
[testing reference](../support/stateful-control-plane/testing-and-acceptance.md).

| Layer | Required procedure | Result | Evidence |
| --- | --- | --- | --- |
| Unit | Test form/state validation, action eligibility, lifecycle conflicts and late/session-invalid responses. | Passed. | Web coverage includes `web/test/storage-targets.unit.test.ts`, `web/test/resource-client.unit.test.ts` and `web/test/durable-jobs-state.unit.test.ts`. Python coverage includes `tests/unit/test_target_jobs_api.py`, `test_storage_provider_api.py`, `test_job_ipc.py` and the wire corpus. The earlier focused Python result was 51 passed in `gate-20261127/final.log`. |
| Integration | Run components and real API/provider fixture integration for registration and Library destination edits. | Passed on installed and source fixtures. | Installed case `a5c4242cde92` joined browser admissions to the selected API, SQLite authority, enrolled broker, and workers. Source coverage includes `web/test/storage-targets.component.test.tsx`, `web/test/resource-configuration.component.test.tsx`, `web/test/database-api/database-api.spec.ts`, `tests/unit/test_native_issuer_fixture.py` and `test_storage_provider_native_receiver.py`. |
| Functional | Run built-browser register/test/select/sync/inspect/disable journeys with two owned targets, including accessibility and outage cases. | Passed on the installed pair. Source accessibility exercised separately. | Six browser jobs passed on the two owned NFS roots, with four exact read-only consumer copies. Ordinary managed withdrawal retained the indexed locators while the original stayed readable. The separately built Chromium/SQLite/TLS fixture recorded keyboard focus and activation and zero axe violations on the two checked controls. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey. | Passed. | `rtk proxy .venv/bin/python scripts/check-docs.py` passed on 242 human documents and 44 helpers. Document dispositions and the source browser evidence are retained below. |
| Repository gate | Run the strict web and build gate under current `docs/development.md`. | All 28 steps passed, including 19,202 default tests and 16 installed-wheel tests. | `rtk proxy scripts/check.sh --require-web --with-build` on `8e5bbea65872aed3722790a66ebdb98f62531c6a`, tree `e48e0e8d20e9c68dcf5f1456a5425cb2584913be`. Verified on 2026-11-28 UTC. Receipt `/var/local/s3g.vunsk6ol/verified.json`, SHA-256 `8e4098d5188d813ac4bd59ffa0a934d74a9cf7cc3fc4cde2b64953ce8b0c42bb`. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

STG-005 completed on `d65855ac`. Extend the existing Administration and
database Library workflows. The UI reads the approved binding list and
uses optimistic version checks for destination changes. Sync and Plan must
bind the saved version and destination at admission. Test/Adopt and any
eligible new initialization are independent explicit actions. Qualify the
built UI through the enrolled provider, actual worker and two owned targets.
Use separate receipts for the normal installed journey and the source
browser fixture. Protect the original archive and original-only reader.

The implementation updates the existing guarded admission, observed placement,
and provider readiness contracts in `docs/invariants.md` and ADRs 171, 177 and
179. It keeps the existing target and job namespaces. The original REST and
indexed CLI paths continue to use the original archive.

### Installed acceptance

Case `a5c4242cde92` ran on the writer on November 28 UTC with installed
hfcache 0.3.13. The installed wheel SHA-256 was
`b4d3117f3ce733b8dc24cd487afe0c6546f7757de55ec169350caad771edb231`.
The browser manifest was
`91e270a7b5b81170e1f6ef237b58662fa1ca2d2f4daa20aff6fef6dff2be48ef`.
The earlier `c5afee9c` candidate retained the installed `2a113511` product, browser and dependency inputs. The final browser also repairs qualified Cancel and Retry. The installed native provider, API and worker code still match the paired run. The rebuilt browser action results appear below.

The browser registered the approved managed share and observed Test/Adopt
through Ready. The physical baseline established that both new repository
names were absent on both sources and retained unrelated historical copies.
The browser added model and dataset to the original, then edited each saved
destination to managed while retaining the original copy. Model Plan and
model and dataset Sync succeeded on each target. Each job joined its sealed
scope, Library version, original result, and actual worker attempt. Four
distinct locators joined the immutable manifest, private Sync report, and
payload copied from the corresponding read-only published subtree. The
installed browser exercised keyboard activation of the registration
disclosure, the enabled destination choice and exact Files & manifest links.
The separate source journey supplies the axe evidence.

The browser drained and disabled the managed target. The enrolled workers
stopped before the broker's ordinary managed withdrawal. The browser and
native REST remained available. Managed observations became stale and
incomplete while retaining the exact locators. The original stayed available
with complete coverage. A wrong-target request returned 404 when coverage
could establish absence and 503 for incomplete coverage. The healthy and
outage SQL cuts also passed installed-wheel CLI and MCP parity on four
locators and file hashes. The separate scratch listener opened the immutable
backups and exposed the existing fourteen read-only MCP tools with dedicated
credentials. Its qualification exercised discovery, paginated revisions,
references, manifests and exact catalog reads. The indexed CLI stayed
original-only. Both SQL backup hashes remained unchanged. An independent
SQLite comparison matched every column of fourteen continuity tables across
the two cuts, covering sealed job scope and results, worker messages, schedule
heads, Library versions and placement, target specs, and catalog publications.

The case concluded with an ordinary original withdrawal. Both disposable
children were absent across 41 mount namespaces. All seven enrolled
interlocks were reacquired by device and inode, and the cohort was empty.
The production and distinct direct-consumer mount rows stayed byte-identical.

### Earlier attempts

The original-only run `218530be3bc9` completed its browser jobs and ordinary
withdrawal on the owned original target. In case `559eb8855fdd` the native
manager identity changed after managed admission. The original mount 957 was
later physically retired under separate incident authority. The API exited
normally. The broker and original holder required exceptional termination
after ordinary stop requests did not complete. Independent readback verified
mount absence and original lock reacquisition. The selected realize operation
and its original claim remain preserved with zero result rows and zero jobs.
The incident is evidence for preserved uncertainty and physical retirement.
The new paired case supplies ordinary installed acceptance.

The first new-case Add dataset selector failed before a POST. The failed
receipt and independent SQL observation were preserved. The corrected
listbox selector completed the sole dataset Add. The two-cut read replay
preserved the diagnostic for an initial current-versus-exact selector mismatch
and then passed using the same exact selectors across transports.

The exact `b84f04a6` gate passed 19,201 tests and failed one real Unix
readiness regression before the web/build steps. The test constructed a
receiver without the registered native issuer. The installed receiver had
its issuer. The corrected test exercises a busy manager refusal followed
by readiness through the same peer after release. Both affected modules
passed all 35 tests, with unchanged runtime code and no repeat NFS writes.
The isolated diagnostic and the exact correction are indexed in
`readiness-fix-nov28/review.json` at SHA-256
`cc82908054d11ca1dbd83043dce01a38c9041d257375da2d2220544062722edb`.

### Qualified Cancel and Retry in the rebuilt browser

The `c5afee9c` gate passed 19,202 default tests and built the release. All web
component cases passed, but global coverage reached 88.90% statements, 83.80%
branches and 89.38% functions. Its failed receipt remains in
`/var/local/s3g.5KDtZ9mL/verified.json`. The independent continuation on that
tree in `/home/tyler/s6w.ajtj0qg5/outcomes.json` passed startup, accessibility,
indexed, job observation, recovery, full database UI and 16 wheel tests. Its
React wire fixture rendered 1,200 original Python values and refused four
controls. Updating its former 1,196 expectation matched the approved addition
of four serialized cases. Both real API URL-prefix runs then passed.

Exercising the public browser client found that a valid target-qualified Cancel
acknowledgment had its numeric fields decoded twice. The repair decodes the
server reply once and checks the target job and its storage link. Before
Cancel or Retry transmission, the client retains the key, job and frozen
storage. A lost Retry reply requires the returned child's storage, progress
and parent to match. The workspace reuses that checked result. The per-client
128-key bound, v2 behavior and SQL authority remain intact.

The rebuilt UI ran behind real loopback Caddy/Basic against the actual
selected SQLite API. The workflow dropped two committed responses and
confirmed both through GETs using their original keys. A delivered Cancel
showed confirmation directly. Independent SQL inspection linked three action
rows to their frozen scopes and identified one, zero and one matching-key
recovery GETs for lost Retry, delivered Cancel and lost Cancel. The action
journey joined three workers with exit zero. The separate read journey started
zero workers. Both closed Chromium, Caddy and the API normally. These locally
executed actions used the original target. The earlier NFS case established
actual native execution and the four physical copies on the two test exports.

The commands and archived SQL results are in
`.scratch/uia28/installed-action-handoff.md`. The run summaries are
`.scratch/uia28/.scratch/qualified-source-summary.json`, SHA-256
`8b09b5f5c6e83b47e22059ac6d8ae80fc506f28112b83caa31343a00ef6bd8b1`,
and `action-key-proof.json`, SHA-256
`aaa14d5e0fbb5d0cc60dca381fc342ad50ea3d08bd2b03ee30efa1de468558bb`.
`rtk proxy pnpm --dir web run test:component` passed 5,367 tests. Coverage
was 90.60% statements, 86.77% branches, 91.26% functions and 92.12% lines.
The integrated run and corrected React source read receipts are under
`.scratch/stg-006-execution/browser-action-nov28/`.

### Human document dispositions

Updated [Storage targets](../../../storage-targets.md) and the
[web guide](../../../web-ui/README.md), including
[administration](../../../web-ui/administration.md),
[configuration and tags](../../../web-ui/configuration-and-tags.md),
[Library](../../../web-ui/library.md) and [operations](../../../web-ui/operations.md).
The common tasks use the installed labels and link to the provider and
deployment references for mount, capacity and permission details. Updated the
API, jobs, native deployment, provider, MCP and release-note contracts.
Retained the consumer copy procedure, discovery contract and API client
commands. No human guide was retired. The existing ADR and invariant IDs were
preserved. The [development guide](../../../development.md) documents the separate qualified read and action checks. The command and full page-specific dispositions are in the
external `document-dispositions.md`.

## Completion evidence

Completed on 2026-11-28 UTC with verified local commit `8e5bbea6`. Installed acceptance evidence is indexed below.
Paths are relative to the retained `.scratch/stg-006-execution/` evidence
directory on the writer.

| Artifact | SHA-256 |
| --- | --- |
| `native-installed-a5c4242cde92/installation-results.md` | `ec98c993234b6c9a2bfefe2fa23f2a35f97707ec9ab5586d1adb7afd48ca1958` |
| `native-installed-a5c4242cde92/verified-physical-copies.json` | `b2efda69a22e803f4ad1447b4a0288887626de52bbc31276c273defa1561df1b` |
| `native-installed-a5c4242cde92/verified-physical-worker-reports.json` | `3636c5d4a7a683e3474a4d606b71f2ce5ad1b90eaf4baba77642af400929a79a` |
| `native-installed-a5c4242cde92/verified-placement-continuity.json` | `87846b0c15d659669145275440628aaf46bea9808aa9e3754d6a1b18075e3b68` |
| `native-installed-a5c4242cde92/read-healthy.sqlite` | `e1a5abc395f129709d77a47cad60726ba47f558bf1767ba2b6974063142edb12` |
| `native-installed-a5c4242cde92/read-outage.sqlite` | `aa023c22ac0197c72c1cba3859c2f13bd5adfa35f79d51e5d74e387e44947a5d` |
| `paired-entry-20261127/a5c4242cde92/paired-reader-parity.json` | `c59f7db158b0c7a77d388e94e1b4754115cd9e1a1881785eaeede48ee31b45c5` |
| `native-installed-a5c4242cde92/case-retired.json` | `c2a7262cfacd643bef1d64163a1f1230b19076d7e4b336726be1dff2319b5a09` |
| `native-installed-a5c4242cde92/drained-host.json` | `2d57b94a1b69da5d9aa025555b66b9bf3581fb99921318ccad2357a11ab8a83f` |
| `native-reviewed-559eb8855fdd/incident-retirement/authorized-957-20261127/independent-released-readback.json` | `df3a98b1da31ef8b7d0672e85d683718a4aa3f08b97340091bedf88b52aeb90e` |

The installed command log and named fixture arguments are retained under
`native-installed-a5c4242cde92/commands/`. The browser and reader invocations
are in `paired-entry-20261127/README.md` and `README-reads.md`. The source
accessibility evidence is
`built-candidate/.scratch/built-qualified-accessible/result.json`.
Ordinary two-target acceptance covers authorized Test/Adopt and withdrawal.
Initialization, stopped-job recovery, broader migration and failure drills,
stock or production deployment, and any new host actions require their own
qualification and authority.

Before marking completed, record the final relevant source/tree identity,
acceptance outcomes, exact unit/integration/functional/gate commands, human-document
dispositions, remaining separately authorized operator actions and commit or explicit
uncommitted-delivery state. Update the existing selector/progress handoff as required
without duplicating task status into a second tracker.
