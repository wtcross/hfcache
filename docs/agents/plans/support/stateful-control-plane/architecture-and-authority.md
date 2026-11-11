# Architecture and authority boundaries

## Intended destination

A single active controller owns application SQL. Authenticated REST, browser and
read-only MCP adapters reuse transport-neutral services. Workers receive typed,
authorized work and send observations/progress through a bounded internal protocol.
Artifact bytes remain on named NFS targets; independent consumers use published
read-only exports. Keep the existing Caddy public endpoint for UI, API and MCP.

This is a proposed architecture, not a claim about the reviewed implementation.

## Authority changes by stage

| Area | Stage 1 | Stage 2 | Stage 3 onward |
| --- | --- | --- | --- |
| Library intent and tags | Existing TOML; indexed copy is derived | Database, with resource versions and audit | Database; target-specific placements |
| Job acceptance and outcomes | Existing receipt/runner authority | Database jobs, attempts and durable commands | Same authority; scoped scheduling later |
| Search and display metadata | Database read projection | Database observations plus owned intent | Same, qualified by target/placement |
| Artifact integrity | Exact manifests/publication evidence | Unchanged; DB indexes evidence | Unchanged within each target |
| Secrets and deployment bootstrap | Protected deployment sources | Remain outside editable product state | Remain outside editable product state |
| Archive mutation exclusion | Existing global archive lock | Preserved | Preserved through stage 3; narrowed in stage 4 |

A stage-1 index is disposable derived data. A stage-2 database is **not** disposable:
configuration, accepted jobs and audit history cannot be rebuilt from publications.
The switch is explicit and tested. Never use the stage-1 rebuild command to replace
stage-2 authoritative state.

## Planning constraints to promote into contracts

The labels below are local design labels, not reserved product invariant IDs.

**C1 — Database ownership.** The SQLite database and sidecars stay on a supported
local filesystem, including a block-backed filesystem mounted into one controller
pod. One active controller owns the write lane. Workers/remote clients never mount
or directly open it. SQLite's WAL constraints and network caveats are in sources
S1–S2. Stage 5 does not claim control-plane high availability.

**C2 — Database discipline.** Prefer standard-library `sqlite3` initially. Explicit
transactions, bound SQL parameters, foreign keys on every connection, bounded busy
handling, reviewed migrations, small writes and short reads are required. Verify
configured PRAGMAs by reading them back. Authoritative commits use FULL durability.
No transaction is held across Hub access, NFS I/O, job execution or event streaming.
Only the controller schedules checkpoints. Bound/observe WAL growth and writer
queue pressure. Select a reviewed SQLite runtime with relevant upstream fixes;
inspect `sqlite3.sqlite_version` in each built runtime, not just Python's version.

**C3 — Product state, not opaque file emulation.** Normalize identity, placements,
tags, publications, variant predicates and job state. JSON may preserve bounded
raw evidence and versioned command payloads; it is not a substitute for indexes,
foreign keys or same-variant filtering. Do not introduce a broker, Redis, ORM,
replication service or second database backend without a specific reviewed need.

**C4 — Exact identity.** Distinguish controller identity, upstream repository identity,
storage-target UUID, immutable commit and publication instance. A repair at the same
SHA does not inherit verification automatically. A target ID is never an unchecked
filesystem path. Preserve actual existing archive UUIDs during adoption.

**C5 — Observation is not permission.** Indexed availability, health, sizing and
verification summaries describe recorded observations. Mutation admission/execution
rechecks relevant live authority, mount identity, permissions and capacity. Reads
never repair, initialize, refresh from Hub or grant new content access.

**C6 — Idempotence without pretending distributed atomicity.** In stage 2, persist the
validated nonsecret command and its admission binding atomically before acknowledgement.
Retryable steps use stable identities. Filesystem publication and SQL completion
are separate commits joined by explicit reconciliation; a timeout does not prove
nonexecution. Never reconstruct executable commands from legacy incomplete receipts.

**C7 — Fencing means preventing effects.** Attempt leases and epochs protect SQL
updates. They do not themselves revoke an old worker's NFS write access. Do not
reassign conflicting publication work until the previous executor is known stopped
or actually fenced. Initial concurrency stays within one target owner.

**C8 — Preserve archive guarantees.** Keep repository-complete immutable snapshots,
manifest verification, same-filesystem staging/publication, explicit copy mode,
retention and repair evidence, protected current references, and existing consumer
copy rules. No silent partial snapshots, deletion-on-disable or cross-target hardlink
assumption. Storage movement is a distinct verified operation, not a configuration
side effect.

**C9 — Keep the interface simple.** Library entries, storage destinations and jobs
are the normal vocabulary. Tracking keys, attempts, journals and recovery internals
belong in diagnostics. Do not remove necessary destructive-action confirmations,
authorization or truthful uncertainty in the name of simplification.

**C10 — Preserve security.** Keep REST/MCP/worker/Hub credentials distinct, current
whole-library content entitlement, redaction and inert untrusted metadata handling.
MCP remains exactly fourteen read-only tools, without new mutation tools, prompts
or resources. Database backups and structured command data are sensitive. Use
least-privileged helpers/providers for mounts or cluster effects, not arbitrary
shell execution in the HTTP process.

## Logical model and ownership

| Entity family | Identity and useful constraints | First implementation |
| --- | --- | --- |
| Controller and schema metadata | Stable controller ID, schema compatibility, execution epoch | Stage 1 foundation; execution epoch active in stage 2 |
| Targets | Stable ID, expected existing archive UUID, provider binding/version | One derived legacy target in stage 1; editable in stage 3 |
| Repositories | Upstream endpoint + type + canonical repository ID unique | Stage 1 |
| Library entries and tags | Repository intent/version; normalized tag join; configured/disabled independent of archived | Derived in stage 1; authoritative in stage 2 |
| Placements | Repository/target desired policy; actual copies separate from desired destination | Stage 1 schema seam; stage 3 management |
| Revisions and publications | Repository/SHA, then target/publication ID/generation/manifest digest | Stage 1 |
| File/variant/observation rows | Publication-scoped; extractor/version/provenance/coverage | Stage 1 |
| Health and verification summaries | Observation time and exact evidence scope; not fresh permission | Stage 1 |
| Jobs, items and attempts | Stable public job ID, immutable admitted specification, state/version | Stage 2; do not build a second runner in stage 1 |
| Events/idempotency/audit | Ordered event IDs, principal-bound request digest, durable binding/tombstone | Stage 2 |
| Reservations/execution ownership | Target/capacity-domain/repository scope and attempt/epoch | Stage 4 |

Represent large logical byte counts exactly through SQL, Python and browser wire
boundaries. Do not claim logical bytes equal physical allocation, transfer bytes or
GPU requirements. Retain missing/partial/unsupported metadata as explicit states.

## Implementation seams

Evolve `services/queries.py`, `services/catalog_queries.py` and the existing narrow
MCP query protocols rather than create independent transport algorithms. Keep
pure identity, path, manifest and verification code reusable. A new `state/` or
`persistence/` package is a proposed home for connection ownership, schema migrations
and query repositories; settle its name during DBR-001 and document it once.

Command orchestration moves behind the worker protocol in stage 2, but the initial
executor can remain on the existing host with the existing global lock. Add storage
provider and executor interfaces before adding Kubernetes implementations. Avoid a
generic workflow language or speculative distributed scheduler.

## Deliberately deferred

PostgreSQL, HA controllers, direct-worker SQL, cross-share deduplication, new model
features, per-repository ACLs, a new authentication product and automated NAS dataset
provisioning are outside these five stages. Reconsider PostgreSQL only against
measured contention or an explicit HA requirement; schema portability is a design
consideration, not a promise that migration needs only a connection-string change.
