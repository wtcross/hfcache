# STG-007: Validate multi-target isolation and migration safety

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [STG-006](stg-006-storage-ui.md) |
| Owner | Stage 3 implementation |

## Outcome

Prove target identity, source isolation and non-destructive lifecycle behavior across storage failures.

## Required context

All preceding STG tasks; target migration/rollback and testing references; storage/export security contracts.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Run an explicit overlap/alias matrix: same export via two names, reused sentinel UUID, nested roots, wrong mount and separate exports sharing capacity.
2. Inject outage/remount/permission/probe failures during registration, queued admission, execution and consumer reads; preserve last-known metadata without authorizing writes.
3. Rehearse default-target adoption and rollback barriers with unchanged manifest/sentinel digests; confirm new target records cannot be erased to make an old binary appear compatible.
4. Verify consumer writes fail at the actual disposable NFS server and no helper or browser can bypass expected storage identity.
5. Recheck SQL read latency and bounded collector/provider resources under a failing target. Keep source fixtures and real NFS evidence separately labeled.

## Acceptance criteria

- No alias or lifecycle race grants two owners or writes to an unintended root.
- No outage removes data, invents verification or stalls all metadata queries.
- Adoption preserves exact legacy identities and rollback refuses unsafe singleton assumptions.
- Real NFS enforcement claims are backed by authorized server/client evidence, not local mocks.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

The two-target drills preserve INV-025/026 for migration, stable target and
job identity, and adopted storage. INV-024 and ADR-167/170 were amended for
fresh fixed reads, selected membership, bounded page reuse, FIFO reader
admission and credential-safe REST presentation. The cache keys and cursors retain HMAC-SHA-256 over the same canonical bytes
under the selected authority’s key.
The existing provider and restore decisions remain in force for these drills.
[Invariants](../../../invariants.md), [ADR register](../../../adr/README.md).

## Documentation in this work package

Update storage troubleshooting, adoption/disable procedures and capacity caveats based on actual drills. Retain operator warnings next to actions rather than hiding them behind a generic reference link.

Follow the [documentation maintenance policy](../support/stateful-control-plane/documentation-maintenance.md):
write for human users/operators/developers outside `docs/agents/`, keep common tasks
short and link deeper reference/recovery material. Record each affected human page's
create/update/consolidate/retain/retire disposition and actual link/example checks.
Do not delete agent histories, ADR identity, licensing or provenance as cleanup.

The wrong-mount and sentinel guidance, shared-capacity warning and uncertain
operation steps sit beside their operator actions. [Operations](../../../operations.md),
[Storage requirements](../../../storage-requirements.md), [Browser troubleshooting](../../../web-ui/troubleshooting.md).
The reviewed README hunk links the existing [Storage targets](../../../storage-targets.md)
journey for candidate assembly. The read limits are recorded in [Server](../../../server.md),
[Database operations](../../../database-operations.md) and [Read-index performance](../../../read-index-performance.md).
The invariant register and ADR-167/170 carry the contract changes.
The focused alignment check covered 242 human documents and 44 helpers.
The prior installed case tested the [exact-copy procedure](../../../consumers.md#copy-an-exact-placement)
on both targets. The added README storage-target journey resolves in the detached source tree.

## Validation

The task’s original acceptance procedures are retained below. Exact test nodes,
argv, log identities, timestamps, input hashes and negative attempts are in the
local receipt inventory and its detailed companion. The source-level tests use
owned local roots, actual SQLite transactions and injected host facts. The
installed NFS, direct-consumer and projected-restore boundaries are identified separately.

| Layer | Required procedure | Evidence |
| --- | --- | --- |
| Unit | Target normalization, identity/lifecycle and negative provider authorization. | Initial 31-module focus, documented corrections and follow-ups below. |
| Integration | Two-target migration, remount/failure, indexed isolation. | Six installed SQLite phases, source fault matrix and all qualified service/HTTP load attempts. |
| Functional | Approved disposable NFS provider/consumer and real browser/API. | Native commissioning, four content-verified copies, withdrawal, independent EROFS and ordinary drain below. |
| Documentation | Contracts, links/headings, examples and user journeys. | Human guide dispositions above, actual browser/copy case and aligned documentation in the focused receipts. |
| Repository gate | Strict web/build gate on the selected immutable candidate. | The accepted local commit is bound to its successful exact-tree gate and verified adoption below. |

## Execution notes and interruption handoff

Activated after the installed two-target workflow and strict source gate at `8e5bbea6`. Use the preserved two-target healthy and outage observations and four verified copies. The independent consumer observed EROFS on the provisioned read-only export. Compare the current release and predecessor on isolated SQLite backups and measure the representative qualified SQL and HTTP reads with one collector blocked.

### Storage identity and failure isolation

| Failure or claim | Actual boundary and result |
| --- | --- |
| Duplicate binding/name/sentinel, same export under aliases | Owned registration and provider identity tests refused the collisions with no partial policy or target. Alternate endpoint identities were injected. |
| Nested/covered roots, mismatched mount/device and false independent capacity | Fixture allowlist and native pre-open checks rejected invalid geometry. Two actual enrolled exports had distinct complete NFS FSIDs in one shared pool. Count its headroom once. |
| Missing mount or wrong sentinel | Separate real cases returned HFMNT002 with empty underlays, and HFMNT007 on two resident mounts before any write probe. An independent authenticated GET returned 200 and a Library edit advanced while the provider was active. |
| Failed write/link/rename/replace, remount, queued or running work | Guarded local fault cases exercised incomplete probes, changed identity and unavailable root at reconciliation. Installed STG-004 held an unattempted job on its original lock and retried a Hub transfer failure on the frozen SHA/spec. |
| Managed export withdrawn | The installed browser and API kept the original current and complete, the managed placement stale/incomplete, and all four prior model/dataset locators intact. Wrong-target requests returned original 404/HFAPI007 and unavailable managed 503/HFAPI009. CLI and 14-tool MCP replay used the two immutable SQLite cuts. |
| Consumer enforcement | At 05:25:10 UTC on November 28 an independent UID/GID 1000 capless consumer issued one mkdirat on the approved bare direct NFS export. It returned EROFS/30. Mount 850 and the opened directory matched before and after, and the reserved name stayed absent. |
| Ordinary drain | The managed target drained and disabled through the installed browser. The writer and verifier stopped, one admitted unmount succeeded, then the broker acknowledged stop and retired. Both children were absent across 41 mount namespaces. Seven original locks were reacquirable and no workers remained populated. |

The installed [STG-003](stg-003-host-storage-provider.md),
[STG-004](stg-004-target-aware-execution.md),
[STG-005](stg-005-target-qualified-reads.md) and
[STG-006](stg-006-storage-ui.md) records identify the tested release and boundary.
The independent physical capture retained 14 metadata files and 12,290 bytes
across two targets. The native pair produced four exact verified payload copies.
A saved original-reader packet parsed 695 REST responses, 265 publications and
11,964 manifest entries for 165 model repositories. Dataset proof came from the
two-target installed case. The saved packet required no production payload access.

### Adoption and rollback

The isolated installed 0.3.12 predecessor selected schema 18. Version 0.3.13
froze, prepared and published schema 19 while preserving the original sentinel,
refs, manifest, controller, revision and content identities. The first
namespace setup refused before cutover for lack of its trusted root mapping.
The corrected run protected the original root and used owned read-only inputs.

The old binary refused the selected 19 before opening SQLite, binding a listener
or accessing the archive. Its matched sealed 18 image remained usable in its
private recovery namespace. Registering another target and changing defaults
preserved the original queued job. Ordinary restore rejected the 18 preimage.
Restoring an earlier valid 19 image retained the newer state for reconciliation,
held admission and left release uncommitted. Five original content/identity files
and seven lock identities agreed. This was an installed local SQLite rehearsal.

On the local projection of four NFS publications, the installed restore review
refused the wrong root, a missing managed manifest and an extra byte in an
otherwise equivalent manifest. The independent original remained unchanged
and restoring the exact bytes recovered the baseline. No promotion occurred.

### Read qualification and retained failures

The schema-19 workload used 10,000 original repositories and 1,000 managed placements, with 1,009,834
and 100,980 manifest files respectively. Each full run measures ten classes at two boundaries, once
healthy and once with a managed collector blocked. Each has 20 warmups, 20 concurrent readers and 1,000
measured requests. The four-CPU/8-GiB scope uses four metadata workers and eight SQL readers for
authenticated HTTP and twenty SQL readers for direct service. Warmup outcomes are reported separately.
Server timing includes application entry through the completed final response-body send. Library/facets
have a 200 ms p95 ceiling, Detail/Files 100 ms and blocked/healthy at most 1.25.

| Run | Observed result |
| --- | --- |
| Baseline | 26 findings, 5,262 service errors. Original Detail had 140 healthy and 96 blocked HTTP 503s plus 60 blocked HTTP 200 incorrect original observations. The healthy original Detail importer saw 68,346,712 WAL bytes against its 67,108,864-byte limit. The retained per-class report records each timing miss. |
| First four repairs | Scoped exact detail SQL, proved qualified health, exact-page reuse and warm REST formatting. First focus had 1,026 passes and three failures from SQLite re-preparation and two wire checks. After correcting the constant bound and reviewed wire pins, 424 tests passed. |
| First repaired full | 39,994/40,000 successful measurements. Six healthy aggregate service reads exhausted the lease. Nine HTTP classes had p95 or ratio findings. Three cold technical HTTP warmups returned 503. A separate original-only/two-target cold comparison used the same 172-operation plan and reached the native query limit in both. |
| Second repaired full | 580 focused cases passed with serial native setup, separate fixed locator and bounded Library presentation. All 20,000 HTTP measurements succeeded, with one cold technical warmup refusal. Eighteen healthy aggregate service calls timed out. Facets missed the 1.25 ratio and original/managed Files each missed a p95. |
| FIFO and one-statement Files | Real startup burst had 1,000/1,000 measured successes, 223 returned-handle grants to queued readers, five importer commits and full drain. The joined scope/FK-verified exact locator charged both rows separately. A negative test initially checked the wrong error attribute. Eight corrected regressions and 586 integrated cases passed. |
| Targeted authenticated HTTP | All 6,000 measurements and 120 warmups were correctly bound with one fresh statement/hit. Facets passed. Original Files reached 99.28/126.80 ms healthy/blocked (ratio 1.277), and managed Files 129.39/123.62 ms. Five to eight importer commits/class and both drains were observed. |
| Files presentation and fresh HMAC | Certified bytes still require current credential proof, fresh target/locator checks and both cache budgets. Median worker rendering fell from 855 to 688 µs. Canonical MAC/cursor inputs matched in 73,782 comparisons. An initial endpoint preflight failed before admission. A paired 1,280-request, 12+12-repository HTTP case preserved locator/data/cursor and lowered p95 from 100.37 to 76.67 ms original and 87.31 to 80.96 ms managed. |
| Preceding focused source | 45 tests in indexed queries, cursor privacy and qualified queries/transports passed in 45.97 s. The 27-file input patch was `dd36f4d3…` and wire source digest `498161d7…`. Both wire checks, documentation, lint, format, types and diff checks passed. Production source and wire pins are in the full-start manifest. |

Independent negative attempts, SQL plan and timing breakdowns, class arrays, full commands and SHA-256s
are retained in the detailed Stage 7 draft at
`.scratch/stg-007-preparation/stg-007-target-safety-drills.md`. The receipt manifest
`.scratch/stg-008-closure-assembly/seven-reviewed-inputs-n28.json` resolves each immutable
input/terminal artifact by hash, including the installed NFS/consumer, sealed migration, four full runs
with findings and the focused checks. The initial 31-module test invocation and final 45-case
invocation are recorded in `/var/tmp/s7f.teq4hqhl/focus-result.json` and
`/var/tmp/s7k.SYKzrnWY/focus-result.json`.

### Complete 40,000-measurement result and later Detail evidence

On 498161d7, all 40,000 measured service and HTTP requests were correct. Ten healthy technical warmups
per boundary returned bounded refusals. All 40,800 stored wire slots were checked. Twenty readers
overlapped in each class with 64 service and 109 HTTP importer commits and no importer errors. The one
managed source was held in each blocked phase, guarded archive calls stayed zero, original/managed
generations stayed 1/2 and both servers and sources drained. The full result was `37849a3c…`, exit 1,
with four findings.

| HTTP class | Earlier healthy / blocked p95 (ms) | Earlier finding | Matched healthy / blocked p95 (ms) | Matched ratio |
| --- | ---: | --- | ---: | ---: |
| Aggregate Library | 73.23 / 77.53 | — | 95.69 / 78.68 | 0.822 |
| Original Library | 56.40 / 93.84 | ratio | 62.93 / 57.18 | 0.909 |
| Managed Library | 57.38 / 64.99 | — | 63.22 / 60.26 | 0.953 |
| Desired managed Library | 75.25 / 102.61 | ratio | 71.87 / 70.58 | 0.982 |
| Technical Library | 69.30 / 74.81 | — | 77.83 / 66.24 | 0.851 |
| Facets | 89.28 / 79.42 | — | 74.90 / 69.53 | 0.928 |
| Original pinned Detail | 107.83 / 81.27 | healthy absolute | 71.56 / 68.07 | 0.951 |
| Managed pinned Detail | 80.02 / 122.27 | blocked absolute and ratio | 78.54 / 96.44 | 1.228 |
| Original Files | 79.61 / 98.36 | — | 66.81 / 98.94 | 1.481 |
| Managed Files | 66.56 / 76.54 | — | 73.22 / 69.88 | 0.954 |

Named pinned Detail now joins health and exact retained membership in one statement. Exact Files still
allows repair grace. The typed locator, scope, separate SQL charges, credential checks, cache budgets
and response envelope retain their existing guarantees. Seven focused cases passed. The wire digest is
`5de7aabc…`; all 338 definitions and 167 routes compare equal. The integrated 27-path focus passed 48
cases and seven static checks (`/var/tmp/s7m.ci8wr6tp/focus-result.json`, `d89c4373…`). Four actual
HTTP Detail windows on that source returned all 4,000 measured and 80 warmup responses correctly, with
one statement per hit and complete drain. Original p95 was 71.927/71.799 ms and managed 73.555/71.491
ms. The terminal receipt is `3768f18e…`.

### Matched full result

The peer-reviewed SQLite comparison matched both healthy owners across all 22 read-input tables,
including 1,110,814 file rows, 32,671 memberships, both exact locators and 8,571 current destinations.
Each healthy/blocked pair ran in adjacent complete windows. The first phase alternated by class and
boundary. A real managed collector remained blocked across twenty windows, with zero source calls on
the independent healthy owner.

All 40,000 measurements returned the expected responses. Of 800 warmups, one technical Library HTTP
warmup in each phase returned 503/HFAPI005. Post-import verification accounted for all 40,800 original
wire slots. The importer committed 62 times during service measurements and 101 times during HTTP
measurements, with overlap in each class and zero importer errors. Reader/writer gauges drained,
provider activity and both selected generations stayed fixed, and archive guards recorded zero
attempted reads. All four owners exited zero. The full driver/launcher exited 1 because the Original
Files blocked/healthy p95 ratio reached 1.481 against the 1.25 limit. Its two absolute p95s,
66.81/98.94 ms, each met the 100 ms ceiling.

The complete measured result is `8429d0ecacdaf35460c12de5901cf69daad164530e37aea377bb286ea5557bf3`. The
terminal receipt is `1d0448d593908961d9948ee661cf409743f04cd86cce426d828adbe66fe8a3ad`.

### Original Files follow-up

Eight predeclared adjacent pairs served 500 original Files requests per owner at concurrency 20.
Order alternated, with 20 initial warmups per owner. The authenticated route, immutable publication,
full-size corpus, response timer and limits were unchanged. A real managed collector was blocked
for 119.03 s. All 8,000 measurements and 40 warmups were correct. The importer committed 20 times
during healthy measurements and 17 during blocked measurements, with overlap in every window.
The selected epochs and provider activity stayed fixed. Both owners and the source drained, all
207 product modules matched on each owner, and the launcher exited zero.

| Raw server p95 for original Files | Healthy (ms) | Blocked (ms) | Ratio |
| --- | ---: | ---: | ---: |
| Predeclared 4,000 observations per arm | 89.00 | 77.28 | 0.868 |
| Sensitivity including the earlier 1,000 per arm | 84.88 | 83.45 | 0.983 |
| Earlier failed 1,000 per arm | 66.81 | 98.94 | 1.481 |
| Block 5, highest individual ratio | 69.36 | 70.72 | 1.020 |
| Block 1, highest individual p95 in both phases | 112.40 | 103.17 | 0.918 |

The primary and sensitivity distributions met both limits. Only block 1 exceeded the 100 ms
absolute limit. The raw result is `385a96583c58995453266b5148d98e8f1a054898927c8775eab7fcd6b86569e3`.
The launcher terminal is `125d0c533d66afc3f8eb7b7f0d6882118e69693ce976e00d4b9cdf6dcab9ac17`.

## Completion evidence


The accepted local commit contains the qualified read repairs, safety and migration evidence, operator
guidance and the recorded representative measurements. This local commit is adopted only after its exact commit and tree pass
`rtk proxy scripts/check.sh --require-web --with-build`. The verified
gate outcome, checked object identities and log are bound by
`.scratch/stg-008-closure-assembly/seven/adoption.json` and its referenced strict receipt. Stage 8 owns
final installed-product qualification. Production rollout, migration and release publication require
separate operator authorization.
