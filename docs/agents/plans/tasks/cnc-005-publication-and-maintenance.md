# CNC-005: Serialize publication and coordinate maintenance safely

| Field | Value |
| --- | --- |
| Status | active |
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
| Unit | Test expected-reference checks, generation uniqueness, pins, maintenance conflict rules and stale finalization. | partial | Generation, purge, publication, Sync, retention and crash regression suites passed on the local generation change. Scoped commit and stale-finalization checks remain. |
| Integration | Inject crashes around publication/ref/SQL commits while unrelated jobs run and maintenance competes. | not_run | Planning-only bundle; required fixture and commands must be recorded during execution. |
| Functional | Run actual disposable NFS concurrent sync/verify/prune/repair scenarios and independently verify completed consumer copies. | blocked before child creation | Both approved creator calls returned `EACCES`. Receipt `8f8845f63832` records clean withdrawal of test-3 and test-4. |
| Documentation | Check affected contracts, links/headings, examples and progressive-disclosure journey; retain a reasoned disposition for removed/consolidated human content. | partial | Updated architecture, invariants, AD-05 and archive ownership for lifetime generation allocation. Updated storage-provider and decision 181 for the fixture profiles. Documentation alignment passed for 244 human documents and 45 helpers. |
| Repository gate | Run `scripts/check.sh` and required web/build checks under current `docs/development.md`; parent-stage integrated acceptance requires the strict web/build gate. | not_run | Record actual command, tree identity, date and outcome. |

Preserve failed attempts. Required missing checks leave the task blocked with a
concrete prerequisite; do not invent success or call them not-applicable to bypass
acceptance. Privileged/live/NFS/cluster work needs the appropriate explicit scope.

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

## Completion evidence

None. Before marking completed, record the final relevant source/tree identity,
acceptance outcomes, exact unit/integration/functional/gate commands, human-document
dispositions, remaining separately authorized operator actions and commit or explicit
uncommitted-delivery state. Update the existing selector/progress handoff as required
without duplicating task status into a second tracker.
