# Serve versioned observations from one local SQLite read projection

- Decision identity: 167.
- Status: Accepted design; transport activation requires matching clients.
- Date: 2026-11-10.

## Context

Library and repository views compose multiple metadata reads. Each legacy read
validates archive files before paging. NFS delay occupies shared request workers,
and paging a small result still walks a much larger source scope. Memoizing parsed
bytes under [decision 157](decision-157.md) preserves live semantics but cannot
remove archive availability from the request path.

## Decision

Use standard-library SQLite on supported local storage outside the archive as a
rebuildable metadata projection. One controller owns migrations and writes, with
bounded read connections and an isolated background collector. Model the existing
archive as target `default`; adding targets is outside this decision. Validate
archive UUID, exact publication identity and immutable evidence before importing.
Normalize query fields and file/variant/report collections rather than serialize
an entire catalog as one query input. Promote only coherent validated generations.
Keep last usable observations on scan failure; incomplete scans cannot prove deletion.

Use explicit restart-selected legacy or indexed read profiles. REST indexed reads
use `/api/v2`, with schema-2 `IndexedRead` and a separate read-profile handshake.
MCP retains exactly fourteen tool names, with schema-2 observations in indexed
mode and strict legacy schema-1 in legacy mode. Strict clients must refuse unknown
read schemas. Generated browser contracts must match the selected profile.
Requests never start collection or silently fall back to live filesystem scans.

The startup-pinned profile descriptor is available before initial import and is
included in authenticated UI bootstrap. Reader clients select the read profile
explicitly. The command API and original-operation observers retain schema 1.
Schema-2 reader JSON retains observation provenance through page aggregation.

The matching browser selects its read profile from the validated bootstrap.
An indexed Library load composes compact current and representative publication
facts with search/facets in one SQL statement. Exact file/dependency/report pages
retain their decoded immutable header and original source identity across page
walks. Session-owned query state retains schema2 separately from legacy results,
with the same bounded memory and late-response fences. Initial collection uses
503/HFAPI024, allowing a concise starting state while retaining the four-field
HTTP problem contract. A profile transition requires an explicit UI reload.

Observations declare controller/archive/target scope, generation, imported policy
and curation identity, per-domain times, reconciliation time, freshness and
coverage. A consistent SQL transaction is not simultaneous physical storage truth.
No usable generation yields a classified initializing/unavailable failure, never
successful empty inventory. Cursor identity binds normalized query and generation,
not a full-projection request-time hash. Health changes do not invalidate catalog
continuations. Preserve literal Unicode casefold substring search, tag provenance,
same-variant predicates, distinct-repository facets and current authorization/
redaction. Newly registered secrets must not influence visible query counts.

## Rationale and alternatives

A local derived projection decouples request latency from NFS while keeping portable
archive artifacts and consumer verification unchanged. Standard-library `sqlite3`
avoids an ORM, broker or new runtime dependency. Database ownership of intent/jobs,
PostgreSQL, NFS-hosted SQL and concurrent archive workflows are excluded. A silent
cache behind existing schemas was rejected because stale results would impersonate
live observations. Request-triggered refresh was rejected because it restores the
outage dependency. An incomplete replacement must never erase known inventory.

## Consequences and compatibility

Indexed reads can be stale. Explicit diagnostic commands and all mutations still
check live authority. Existing configuration files, JSON operation/job stores,
publication/recovery algorithms, consumer manifest validation and global archive
mutation exclusion stay authoritative. A matching legacy read profile remains the
rollback path; preserve unknown/corrupt index evidence rather than overwrite it.
No payload transfer, new MCP capability, share or deployment authority is granted.

Contracts: [discovery](../discovery.md#indexed-observations),
[API](../api.md#indexed-read-profile), [MCP](../mcp.md#indexed-read-profile),
[server](../server.md#indexed-read-profile), [AD-12](ad-12.md).
Observation validation: [models](../../src/hfcache/read_models.py) and
[negative contract tests](../../tests/unit/test_read_models.py).

## Local persistence discipline

The controller uses an explicit private local ext4/XFS/Btrfs/ZFS directory with
no archive or operation-state overlap. A stable owner-lock inode excludes another
controller, and its inode is bound in the index. Protected0700/0600 state rejects
symlinks, hardlinks, cross-device files and unknown entries.
Schema/application identity and migration checksums are validated before changing
journal mode. Forward migrations are transactional and unknown state is preserved;
automatic SQLite close checkpoints are disabled before reading a retained WAL.
Read capability uses read-only SQLite connections, query-only mode and an authorizer
that denies writes, attach and all PRAGMAs, including checkpoints. Bounded volatile
import units are serialized by a dedicated writer thread; only that owner can
checkpoint. WAL pressure refuses further writes when a pinned reader prevents
checkpoint completion. No archive work is performed inside SQL transactions.
Runtime selection checks the actually linked SQLite (minimum3.51.3), not just Python.
See [database lifecycle](../../src/hfcache/read_database.py) and
[operator guidance](../database-operations.md).

[Decision 170](decision-170.md) amends writer preparation and control isolation.
Ordinary SQL units retain strict authorization while fixed owner controls use a
separately qualified preparation path. Lost owner-control isolation closes the
writer; existing read-only capabilities, deadlines and checkpoint limits remain.

The controller may reuse successful read-only connections within its existing
reader ceiling. Each lease validates local file/owner identities and starts a
fresh transaction and deadline. Indexed requests capture fresh visibility cohorts;
any general query on a cohort-bearing lease installs that exact cohort before
native SQL. The fixed original and storage-qualified health SELECTs omit unused
SQLite callbacks. An exact publication lookup also uses a fixed parameter-bound
SELECT and checks the complete typed locator against the current cohort. The qualified
health SELECT reads selected health, requested destination
existence and the applicable Library audit count together. Inside the lease its
private row projection applies the captured JSON visibility predicate to each
storage payload and returns only the decision bit. Returning a connection
ends the transaction, removes any installed functions and their request-local
memos, and clears the deadline handler. Healthy idle handles retain no sensitive
cohort. Failed or interrupted leases discard their connection; failed native close
retains the handle/control metadata and ownership until close succeeds. Owner
shutdown closes idle connections after active leases drain. Reuse carries setup
and prepared state while every observation belongs to the new transaction.
The [read-role amendment](decision-170.md#read-role-amendment-2026-11-13) keeps strict
read authorization separate from uncached owner controls while preserving the
accepted writer policy.

## Target and evidence identity

The first projection migration binds the adopted `default` target to the configured
archive UUID without inferring mount health. Repository display identity keeps type
and ID distinct from source endpoint. Immutable publication evidence binds target,
repository, SHA and exact publication ID; current/retained membership is derived and
repair can retain the same publication ordering ordinal. Catalog and health generations
are independent. Scope-qualified foreign keys and the ready-generation selection guard
prevent cross-target joins and staging visibility. Immutable evidence does not cascade
with generation cleanup. Store unbounded numeric evidence as canonical decimal text,
not a SQLite floating-point value. SQL temporary work stays in memory.
See the [private format](../schemas.md#19-local-read-index) and
[projection migration](../../src/hfcache/read_projection_schema.py).

## Reconciliation and promotion

The controller schedules collection independently of request workers. One
source worker reads through the bounded, no-follow metadata capability. It
checks the opened root against the configured NFS mount and refuses nested
mounts or another device in the source. It revalidates the sentinel, directory
and file identities and observed absences, and rereads the installed policy
bytes. An unfinished transaction refuses replacement. A committed repair in
consumer grace can supply its predecessor through the bound retirement evidence,
outside current or retained membership. A supervisor can report timeout while a
kernel call is blocked. The blocked worker retains its one source slot until it exits and
its late result is discarded. The worker holds no SQL or mutation lock.

Only a coherent inventory scan can replace inventory membership. Missing
supplemental files have explicit coverage. If an optional source is malformed,
preserve earlier evidence for the same publication or report scope and record
the incomplete domain. Stage bounded SQL batches with their own generation.
Stage report membership as well as repository membership, since staging evidence
must remain invisible to readers. A single transaction changes selection after
staging succeeds. Restart can discard unselected derived rows and retry without
discarding immutable evidence. An unchanged validated projection can advance
its observation times while preserving the selected generation.

## Completion hints and observed health

After the command lane persists a terminal domain result, it can notify the
collector of affected observation domains and repository identities. Hints
coalesce in one volatile slot and fall back to target scope when precision is
unavailable. A hint has no write authority and its loss cannot change a receipt.
The collector still validates coherent scope before selection. Startup and
periodic scans cover lost notifications, direct CLI operations and external edits.
Repeated failures back off within the one-source limit.

Collector heartbeat, pending scope and classified failures have their own
observation version. Capacity and verification estimates use separate bounded
source phases after catalog import. Their last successful observations retain
their times and catalog provenance. Indexed health reads SQLite only. Command
admission and archive readiness continue to use their existing live checks.

## SQL read capability and page scope

Indexed queries use a single short read-only transaction. Fixed visibility
functions filter known secrets before predicates, counts and facet grouping.
A query captures the current registry and refuses if it changes before the
response is assembled. Bounded continuation tokens bind the controller,
generation, authenticated read scope, normalized intent and position. They do
not hash or retain the catalog. Health updates preserve catalog paging identity.
Exact reads use the selected publication and its original evidence. File,
dependency and report collection pages carry their bounded projection identity.

Catalog coverage is evaluated once in a materialized publication-state relation.
Matching variants follow the selected repository and exact publication before
their keyed variant lookup. This retains one composed SQL statement while avoiding
a generation-wide variant/type-only repository cross product. Regular regression
checks inspect the plan shape and keyed lookup. Hardware-sensitive latency targets
are validated separately on a reproducible concurrent corpus.

Visible dataset formats are materialized once inside the same query for page
enrichment and format facets. This preserves the exact publication joins,
visibility predicates and global coverage while avoiding a generation-wide format
scan for every page row. This is a transient SQLite relation, not retained result
state; snapshots, query deadlines and the existing cache bounds remain unchanged.

Visibility shape prefilters preserve the prior ASCII/Unicode and known-secret
semantics. Connection-local scalar and ASCII-JSON predicate memos expire with
their read snapshot and retain fixed, bounded inputs. They never reuse decisions
across a changed registry capture.

The existing snapshot-local ASCII JSON memo may retain separate lazy raw-text
and structured-JSON visibility proofs for the same key. Variant eligibility may
reuse only the raw proof under its existing truthy-original/unescaped fast path;
a JSON proof is not a raw-text or eligibility proof. Computing one predicate
must not eagerly evaluate the other or change malformed-input exceptions.
An uncomputed placeholder may occupy the same bounded key entry; it proves
nothing. Failed predicates retain an uncomputed slot, never a cached exception
or visibility result, and each later request repeats the original evaluation.
Escaped, non-ASCII, oversized and failed-fast-path values retain the original
fallbacks. The same 64-entry/two-MiB key bounds, snapshot lifetime and independent
raw credential-registry delivery fences apply; this adds no second memo.

## Bounded result reuse and delivery

Library, search, facets, detail, variants and exact manifest header/file/dependency
pages may reuse immutable successful slices in a controller-owned memory cache.
Opaque HMAC keys bind the authenticated visibility cohort, controller/catalog
generation, normalized intent, page size and position. Every request opens a new
SQL snapshot, reads current health and validates its cursor before lookup, then
repeats visibility and response-budget checks. Freshness, health and continuation
metadata are evaluated on each read. Health, capacity, estimates and failed reads
stay outside the cache. Uncached queries retain their existing deadline.

The cache retains at most 128 entries, 16 MiB encoded total and 1 MiB per entry.
These compact UTF-8 accounting bounds carry additional Python object overhead.
Each entry retains the existing deeply frozen result and its
exact compact ASCII JSON payload size. Hits reuse that
already projected result and combine its size with fresh wrapper metadata for the
response budget. Caller-facing data remains an independent mutable copy. Epoch
checks reject insertion after a reset. Numeric hit/miss accounting and uncached
cold costs accompany performance evidence. Unit checks establish accounting and
isolation rather than hardware-sensitive latency. This grants no writer,
configuration or job authority.

Latency qualification uses a declared finite warmup and separately reports cold
costs and bounded refusals. Native job/configuration pressure is required during
the exact measured interval; warmup may precede those writes after the actual
attempt grant and visibility cohort exist. Ordinary cache admission and fresh
snapshot, health, visibility and budget checks still apply. This does not promise
successful uncached queries under write load or permit changing the measured
targets, discarding attempts, pinning a cohort or reclassifying failed runs.

Indexed JSON sizing uses `bounded_json_size` to prove the compact ASCII length
before `bounded_json_bytes` invokes the native encoder. A cache hit carries its
separate exact ASCII data-size proof through the internal query result. The
worker sizes fresh wrapper metadata with a null data slot, then combines it with
that proof. Its faithful copies of admitted finite, plain JSON data retain the
same size. The final native encoding must match the exact sum and fit the
transport budget. Misses use the complete preflight. Indexed REST constructs and
checks its complete schema-2 wrapper in the metadata worker, then delivers its
sealed immutable bytes. Later mutation of a model cannot change that body.
ASCII escaping preserves decoded values and immutable source digests. Legacy
reads use the existing streaming encoder.

On a sized cache hit, the envelope's admitted JSON data is already a fresh mutable
tree owned exclusively by the metadata worker. Metadata passes through typed JSON
serialization with an empty data substitute, then the worker attaches that same
fresh tree at the existing data key. This preserves field order and exact values
while avoiding a second structural copy. The original DTO and response tree stay
private through validation and byte sealing. Caller-facing copies remain isolated
from the cache, and later DTO mutation cannot alter the sealed REST body.

Structural freezing and copying may handle exact built-in JSON scalar types
directly before generic mapping checks. Thawing an exact immutable mapping proxy
also uses a direct recursive dictionary copy. Mutable containers still receive fresh
copies, and mapping/subclass fallbacks retain their existing behavior. This
specialization changes neither retained data, encoded-size proofs, visibility
captures nor transport bounds.

A private `RedactionSnapshot` captures the raw registered-credential tuple before
query execution. The worker refuses if sanitization would alter the strict indexed
payload or the tuple changes during query execution or encoding. The request checks
that capture again after worker completion. A newly registered case variant
invalidates this capture even when the query visibility cohort is unchanged.
The capture is never serialized. MCP retains its final bounded transport
redaction and byte checks after SDK serialization.

[Decision 169](decision-169.md) separates the immutable registry snapshot's short
data lock from registration stability across database commits. Current capture and
delivery fences remain unchanged, including generic callback behavior.

The indexed worker checks an owned JSON tree against canonical sanitization with
`is_sanitized_json`. An unchanged plain tree passes without allocating a sanitized
copy. Other decisions use the complete canonical comparison, preserving refusal
and exception behavior. Request-local memos retain at most 128 key classifications
and 256 string checks, each limited to 256 Unicode characters. Their character
payload is bounded by 384 KiB plus object overhead and is cleared on every exit.
The check captures its own raw registry guard, and the outer worker capture fences
the complete query/encoding/delivery interval. Existing callers of `sanitize`
retain their canonical copying behavior.

Cache admission may certify that its deeply immutable JSON payload equals canonical
sanitization under a captured raw credential registry. A hit may reuse that positive
certificate only while the exact raw registry capture remains current. The worker
then checks its fresh wrapper metadata and keeps the outer query/encoding/delivery
fence. An absent or expired certificate requires the complete predicate. This
certificate covers the immutable data subtree only. Observation, authentication,
continuation, warning and error metadata retain their per-request checks. Its
private snapshot reference is retained within the existing entry ceiling and
Python object-overhead accounting.

A qualified Library, exact Files or publication-pinned Detail entry may retain a
compact ASCII encoding of the admitted data when its positive sanitization proof covers that data. Charge every retained
byte against the existing per-entry and total limits. If that copy does not fit,
keep the normal slice admission. A qualified REST hit with a current proof
encodes the fresh typed wrapper and inserts the exact bytes at its envelope data
field. Check the complete projected size and the final encoded length. The outer
registry checks and delivery fence apply. An absent or expired proof uses the
normal full presentation. MCP and other typed readers receive complete models.

## Database authority profile amendment (2026-11-11)

[Decision 168](decision-168.md) defines explicit database-owned product intent
and executable jobs after tested cutover. It narrowly supersedes legacy
non-resumption and TOML-only product intent for that selected profile. Legacy
receipts/fences, archive evidence authority, protected bootstrap/helper effects,
private verification and global archive exclusion remain in force. The source
implementation now provides the explicit selection and fenced maintenance workflow
in decision168. Installed selection still requires separately qualified host
bindings and an authorized protected operator transition. Source availability
grants no authority to operate a deployed archive or enable scheduling.


## Opaque cursor presentation refinement (2026-11-11)

Random URL-safe Base64 MAC bytes can accidentally spell a recognized credential
shape such as `hf_...`. The strict response privacy check correctly withholds that
string but thereby refuses an otherwise valid indexed page. Emit the same bounded
opaque token using `.` instead of `_`, retaining URL-unreserved characters and
identical length. This structurally excludes that false-positive shape without
weakening any privacy check or changing cursor body format, MAC or scope binding.

The decoder accepts either complete canonical presentation (previous URL-safe or
new dot form), rejecting mixed aliases, padding, malformed tokens and invalid MAC/
scope. Clients continue treating cursors as opaque; schema2, query budgets,
publication identities and fourteen MCP tools are unchanged. This is ephemeral
continuation encoding, not a durable archive format or authority change. A restart
still invalidates old in-memory signing authority as documented. Known credential
collisions continue to refuse; no skip, retry or new random-signing loop is added.
The [deterministic cursor privacy regression](../../tests/unit/test_indexed_cursor_privacy.py)
exercises service, real REST/client and MCP continuation plus legacy decoding.

## Multiple-target design amendment (2026-11-14)

[Decision 171](decision-171.md) retains schema-2 single-target compatibility pinned
to the original archive and requires explicit target/cohort identity for new
versioned multi-target reads, caches and cursors. Per-target health and generation
selection cannot weaken coherent promotion, outage isolation or metadata trust.
The original projection/schema history is preserved; activation requires matching
implementation, clients and acceptance.

### Qualified reader implementation

The database storage profile exposes an additional handshake at
`/api/v3/reads/profile`. A request selects the original controller projection
and the requested managed generation heads in a single SQLite snapshot.
Target and desired-placement filters select observed copies and Library
intent respectively. Queries bind their cursor to the authenticated visibility
cohort, selected generations and relevant Library membership. Each exact read
has one target. Its immutable locator pins the consumer's export and manifest.
Qualified manifest file pages and publication-pinned catalog detail can reuse a
successful data slice in the existing bounded cache. The key includes the exact
request, selected target and observation. Every hit independently resolves and
checks the publication locator in the new SQL snapshot before returning the page.

Use the existing collector slot for all sources. Before promoting a managed
scan, the collector verifies the provider-approved source from its own view
and compares the target and spec with the current SQL selection. A failed
source keeps its last usable generation, with a separate health observation.
A blocked source retains the slot until it drains. Read requests can keep
serving the other selected catalogs throughout. [Target-qualified discovery](../discovery.md#target-qualified-discovery)
