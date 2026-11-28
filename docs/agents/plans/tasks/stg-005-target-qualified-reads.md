# STG-005: Expose storage-qualified metadata and consumer locators

| Field | Value |
| --- | --- |
| Status | completed |
| Plan | [Stage 3: Multiple storage targets](../2026-11-10-plan-multiple-storage-targets.md) |
| Depends on | [STG-004](stg-004-target-aware-execution.md) |
| Owner | Stage 3 implementation |

## Outcome

Present a unified library while preserving exactly where each publication exists.

## Required context

STG-002/004; indexed query services, REST/MCP read contracts, API-backed reader client and consumer examples; `docs/consumers.md`, discovery/API/MCP references.

Read only relevant sections. Abbreviated Python module paths are rooted at
`src/hfcache/`; see the [source map](../support/stateful-control-plane/source-map.md).
The active repository's scoped instructions and contracts take precedence over stale
path assumptions. Do not load unrelated stage tasks or full history by default.

## Implementation requirements

1. Add target/placement filters and summaries to the versioned library/detail/read contract while keeping one repository identity and exact per-target publications.
2. Return consumer locators with explicit target/export identity and relative publication paths; never infer a target from display name or return credential-bearing mount data.
3. Keep healthy-target metadata available when another collector/provider is unavailable, with per-target freshness and coverage rather than one global empty/error projection.
4. Preserve the fourteen MCP tool names and read-only scope; add validated target selection only through the reviewed read-schema compatibility path.
5. Regenerate strict clients/wire models and refuse ambiguous unsupported legacy actions. Do not convert target selection into a per-target authorization claim.

## Acceptance criteria

- Same repository/SHA on two targets has distinct correct locators, integrity and availability observations.
- Target filtering cannot accidentally mix bytes/verification from another publication.
- One unavailable target does not invalidate all healthy-target data or hide its own last-known rows.
- Legacy default behavior is explicit and cannot silently follow an edited default target.

Documentation and applicable validation below are part of these criteria, not optional
follow-up work. Stay within the parent stage's authority and non-goals.

## Contracts, invariants and decisions

Before editing, review affected entries in `docs/invariants.md` and the relevant ADR
index. Amend/supersede changed requirements with the implementation, preserve IDs and
allocate new decisions from the existing namespace only when an actual design choice
needs one. Record the impact here, including a reason for any no-impact conclusion.
A task or a passing test does not itself override a technical contract.

## Documentation in this work package

Update consumers, API/MCP/discovery and library detail guides. Clearly separate metadata service entitlement from the server-enforced read-only export requirements.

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
| Unit | Test target filtering/joins, locator validation, coverage aggregation, exact identity and compatibility negatives. | passed | The qualified and original-only reader tests passed in the strict suite. Fourteen ordered SQL comparisons matched on the 10,000-repository fixture. |
| Integration | Run REST/CLI/MCP parity and export-locator tests against a two-target database with one unavailable source. | passed | The final wheel read both native SQLite cuts through REST, CLI and fourteen MCP tools. |
| Functional | Use independent consumer-copy verification against each owned target export and inspect corresponding browser/API/MCP metadata. | passed | An independent consumer verified four live owned NFS publications. Built Chromium inspected all four recorded locators through TLS and Basic and reopened the original bookmarks after withdrawal. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | passed | The source gate passed contract, link, example and human documentation checks. Page dispositions are in the human-document review. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | passed | All 28 strict steps passed at d65855ac, including 19,190 default tests and 16 installed-wheel tests. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

## Execution notes and interruption handoff

STG-004 completed on `a7122b92`. The qualified profile will select the
original and managed catalog generations inside the same SQLite snapshot.
Collection retains the single source slot. Public locators bind the stable
target, archive UUID, publication ID and export-relative paths. The original
unqualified reader remains pinned to its adopted archive.
## Completion evidence

STG-005 selects current Library intent and each archive's observed catalog independently in a SQLite snapshot. REST read schema 3, the API-backed CLI, the built browser and the fourteen read-only MCP tools expose the retained target identity. Read schemas 1 and 2 keep their original archive. ADR-167, INV-024 and INV-026 cover read isolation, one SQL authority and target-qualified immutable publications. The collector keeps one slot and rechecks the held filesystem and sentinel before selecting its generation.

The installed isolated native 0.3.13 wheel `f20f3005` captured model and dataset revisions from both owned NFS roots. The identical repository and revision on each target had a separate publication, export UUID and manifest digest. A separate account copied the four exact saved locators. All four payloads and eight physical job reports matched their respective manifests and database rows. An ordinary managed withdrawal left its last selected generation 2 stale and incomplete. The original stayed current and complete on generation 1. The ordinary final withdrawal released the seven original locks. Both target mounts were absent in all 38 enumerated mount namespaces. The earlier reader refused the projected kernel-volume file and withdrew both mounts. The repair verifies that read-only file's stable mount identity including propagation flags.

The final wheel `27b69505` kept all physical capture and custody modules identical. Its stock API client and fourteen MCP tools read the same two closed SQLite files through independent authenticated API listeners. Four public locators, eight report/verification observations, published files and legacy original-only reads agreed with the native REST frames. Observations aged with real wall time on replay. The final reader also parsed all 695 saved original responses and 11,964 manifest entries. The semantic digest `ec51bed6` matched the prior reader. This compatibility check used local evidence and read zero additional production archive bytes.

The first representative Library request exceeded the one-second SQL lease on the retained local synthetic database. Correlated membership lookups scanned the selected generation for every row. Keyed membership seeks, filter-sensitive SQL and authority- and observation-bound catalog cache entries fixed that path. Fourteen paired ordered SQL comparisons agreed and 29 target/legacy tests passed. The 10,000-repository, 1,009,834-file input returned 25 groups in 430 ms on aggregate, 377 ms with an observed-target filter and 344 ms with a desired-target filter. The SQLite snapshot budget stayed at one second. The source fixture had one target and a cold application result cache. The 20-reader healthy/outage workload is an open STG-007 check.

The source browser journey used the normal built application through Caddy, Basic and Chromium against selected SQLite. The browser exercised distinct placements and qualified revision/file links, filtered the Library by observed and desired target, and reopened the original bookmark with the other target unavailable. The source fixture supplied mount observations for that browser journey. The physical proof, independently frozen database reader proof, and source UI qualification have separate records. Documentation alignment covered 242 human guides and 44 helpers. The human-page dispositions, commands, original failures and exact artifacts are indexed under the ignored STG-005 execution directory.

The production-built Chromium UI also read the physically collected SQLite cuts using the matching frozen assets and API wheel behind trusted Caddy TLS and Basic authentication. In both phases its four model/dataset locator panels and revision/file views matched the actual NFS manifests, files, and native REST frames. After the server changed to the outage snapshot, both saved original bookmarks reopened on the same origin and resolved the original files. The managed rows showed unavailable while the original placements still showed their last observations. The backups aged at real wall time. The contemporaneous native probe established freshness and coverage at withdrawal. Both SQLite images kept their recorded SHA-256, and Chromium, the local API and the proxy exited. The final browser receipt SHA-256 is `2541b253c40ded2ee6517a0218375055628220e0e50add5cb17fa8193a75d202`.

The strict gate on tree `84785968` recorded one unsuccessful measured HTTP
request. Its assertion retained only a count. The original cause is unknown.
The unchanged candidate then completed 176 measured HTTP requests and eight
warmups successfully. The final test retains the actual failing response,
workload and phase. A deliberate invalid cursor preserved HTTP 422/HFAPI006.
The successful full gate retained 176 HTTP and 80 service measurements plus
eight warmups on each interface. All succeeded.

On November 24 the local delivery `d65855ac042bc8f89cef943202deaa825c1ab7a1`
(tree `651d531621604f946c5eafb269017ca6d9955a22`) passed
`rtk proxy scripts/check.sh --require-web --with-build`. All 2,143 inputs
matched after the 28 steps. The default suite passed 19,190 cases in 6,697
seconds. The web checks passed 4,895 unit tests, 5,288 combined tests and
16 sandboxed browser cases. All 16 installed-wheel tests passed. The three
locked wheel profiles and Caddy journeys passed. The strict wheel SHA-256
`27b69505664b04a467cfbed1ff1bf27364f9b060b31296e557a4cda159ce4889`
matched the independently qualified reader wheel. The gate log SHA-256 is
`c35ade8e66b62a94a19c13e3a93fc65f39012f21d6e142e6c65a0593142bb1a4`.
Production release selection, backup and rollout remain separate operations.
