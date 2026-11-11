# Stage 1: indexed-read contract and compatibility

## The contract that changes

The existing reads inspect filesystem authority. The new read profile returns
validated, last-observed application metadata from SQL. That semantic change must
be visible in a versioned response, not hidden behind an unchanged schema that
claims current filesystem truth. Stage 1 does not move command or configuration
authority into SQL.

Use an explicit restart-selected indexed-read profile. Keep legacy v1 routes and
legacy command observers intact during the migration window. Put the new REST read
surface under a versioned namespace such as `/api/v2`; finalize exact route names
in DBR-001 before generating browser contracts. Do not expose model payload bytes.
The web UI uses the indexed profile only after matching bootstrap/wire validation.

The MCP tool names and authority remain unchanged. Its independent metadata wrapper
must version the observation semantics (proposed schema 2); update the deterministic
client and output validators. Legacy mode retains its existing schema. An old client
must get an explicit unsupported-contract failure, not accept stale observations as
live facts. This is application read-schema compatibility, not a new MCP protocol.

## Read-surface matrix

| Surface | Indexed profile in stage 1 | Compatibility/execution boundary |
| --- | --- | --- |
| Library search and facets | Joined rows/facets/coverage in one short SQL snapshot | Preserve substring/tag/same-variant meaning; pagination can change only under the versioned contract |
| Repository inventory/revisions | Exact identities, configured vs archived, per-target summaries | Disabled/unmanaged/unpublished remain independent states |
| Repository details, file pages and cards | Imported validated manifest/card observations, safely rendered | No on-demand NFS read or card extraction |
| Current reference | Last observed current publication with observation age | Do not certify the file still exists; exact locator remains pinned |
| Exact manifest | Validated cached manifest evidence and paged file/dependency projection | Preserve original manifest identity/digest; no substitution of a newer publication |
| Status and target health | Last observations, collector state, timestamps and errors | Explicit probes/diagnostic commands remain separate |
| Verification estimates | Last computed bounded estimate with time and assumptions, or unavailable | No request-time stat walk, hash, confidence upgrade or invented throughput |
| Existing run/verification reports | Imported original report identities with immutable evidence | Missing import is not proof that execution never occurred |
| All fourteen MCP tools | Same underlying indexed query services for corresponding reads | No extra tools, refresh, writes, arbitrary paths or credentials |
| Existing operation key lookup/result/readiness controls | Existing command authority; not silently replaced by a projection | Redesign belongs to stage 2; may remain legacy local-state reads |
| Managed configuration read/edit/apply | Existing protected configuration workflow | Database ownership and simple editing belong to stage 2 |

The zero-NFS/zero-Hub requirement applies to the indexed surfaces above, including
all fourteen tools when the indexed MCP profile is selected. It does not pretend
that an explicitly requested diagnostic or a mutating job can operate without storage.

## Response and consistency requirements

A response identifies its read schema, controller/archive scope, relevant target,
projection generation, imported policy/curation version, last complete reconciliation
and per-domain observation times. Distinguish at least initializing, current-as-observed,
refresh-pending, stale, unavailable and incomplete coverage where applicable. Time
alone cannot establish current physical existence. If no usable projection has ever
existed, return a classified initializing/unavailable result, not an empty library.

One SQL transaction binds rows, requested facets, counts and their coverage. It is
not a claim that all NFS files were observed at the same instant. Keep catalog
identity separate from rapidly changing health and later job-progress versions.
A health heartbeat must not invalidate every catalog cursor.

Use bounded opaque continuations tied to normalized query, scope, sort order and
catalog generation. Do not hash or read the entire filesystem projection on each
page. For the first implementation, rejecting an obsolete generation with a clear
stale-cursor response is acceptable; retaining historical database snapshots across
HTTP requests is not required. The UI may restart once with an explanation; never
loop or silently collect all pages.

Search preserves Python's established casefold/literal-substring semantics. SQLite
NOCASE is not an equivalent substitute for full Unicode casefolding. Precompute
normalized search values or use a tested deterministic query expression. Full-text
search is not required and must not silently replace literal substring behavior.
All technical predicates must hold for one eligible variant in one selected
publication. Facets count distinct repositories under the same full query. Coverage
is computed for the declared candidate scope, not from the loaded page.

## Projection ingestion

Use a bounded background collector isolated from HTTP/MCP worker capacity. Slow or
blocked NFS must not exhaust request threads. The collector reads legacy authority;
the controller alone commits SQL batches. Initial import is an explicit local-state
operation with no archive mutation and no automatic archive initialization.

A generation is not visible until its validated import unit is complete. Establish
coherent source identity using an existing ownership/drain boundary or validated
read/re-read checks; document the chosen granularity. Ingest policy and curation
identity together with their projection. Do not merge records from different
archive UUIDs or mislabel a partially scanned scope as complete.

After existing commands complete, send bounded refresh/invalidation hints for their
actual affected scope. Those hints are not atomic with legacy publication, so a
startup and periodic reconciliation path must close missed-notification windows.
Do not claim that best-effort hooks guarantee lossless updates. Read-only external
edits and restores require reconciliation as well. A GET must never start the scan.

A failed, timed-out, budget-exhausted or unreachable scan preserves previous rows and
marks freshness/coverage honestly. Remove an indexed membership only after positive
validated deletion/retirement evidence or a successful coherent full-scope scan;
absence from an incomplete scan is not deletion proof. Preserve immutable report
history independently of current inventory membership.

Rebuild into an unselected generation, check identities/counts/digests, then switch
visibility atomically. Keep prior usable data until switch success. An incompatible
schema or suspected corruption is not permission to overwrite unexplained state.

## Request-path safety and caching

Enforce bounded reads, read-only SQL capabilities, auth scoping, current redaction
and inert metadata semantics. Ingest-time sanitization alone is insufficient when
credentials/visibility policy change; invalidate affected projections or enforce
current safe projections without leaking values through facets or fingerprints.
Caches and browser stores are scoped to authenticated authority/session and cleared
on invalidation. Cache refresh reads SQL, never silently falls back to legacy scans.

Mutations ignore cached health as authorization and recheck live state. A displayed
publication can disappear before a consumer copies it; consumer manifest verification
and error handling remain required. Use source-isolated tests to enforce this boundary.
