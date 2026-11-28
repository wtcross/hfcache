# Measure indexed browsing

Use owned synthetic data to compare indexed read latency, query work and outage
behavior. The benchmark creates a new local projection and retains its evidence.
Results describe that runner and corpus. Installed rollout and production
measurements require separate authorization.

## Run the representative workload

Prepare the [locked development environment](development.md#python-development-environment).
Use local storage with enough room for the database, WAL and retained evidence.
Choose a fresh workspace and a unique transient unit name for every run. On a
Linux user manager with resource controls, this command applies the documented
four-CPU/eight-GiB budget to both fresh seeding and measurement.

```bash
systemd-run --user --scope --quiet \
  --unit=hfcache-indexed-benchmark-example \
  --property=MemoryMax=8G --property=CPUQuota=400% \
  uv run --locked --extra server --extra mcp python scripts/benchmark-indexed-reads.py \
  --workspace .scratch/indexed-benchmark-example \
  --repositories 10000 --files 34 --readers 20 --samples 1000 --warmup 20
```

The corpus includes configured-only, disabled and unmanaged records, three retained
publications per archived repository, a repaired predecessor, Unicode and type/ID
collisions, partial/unsupported observations and exact large integers. Actual table
counts and sizes accompany the result. Manifest metadata represents the payload
files in this fixture.

The run exercises Library with requested facets, a retained technical filter,
exact detail and file pages through both service serialization and authenticated
loopback HTTP using the REST reader bearer class. Twenty reader workers run with
bounded staging writes through the
existing single database writer. Source-denial tripwires and an actual blocked
collector qualify the outage phase. Each phase records its source state and rejects
an already-unavailable baseline as an outage comparison.

## Measure reads during job and configuration writes

The default workload above measures catalog-import pressure. Use a separate fresh
workspace with `--authority-pressure` to add native job progress and Library
compare-and-swap writes. Keep a fresh default-mode result from the same source and
runner as the reference; an older release's result is historical evidence.

```bash
systemd-run --user --scope --quiet \
  --unit=hfcache-authority-pressure-example \
  --property=MemoryMax=8G --property=CPUQuota=400% \
  uv run --locked --extra server --extra mcp python scripts/benchmark-indexed-reads.py \
  --workspace .scratch/indexed-authority-pressure-example \
  --repositories 10000 --files 34 --readers 20 --samples 6000 --warmup 20 \
  --authority-pressure
```

This optional stress envelope adds one serial native progress producer, capped at
20 reports per second, and one serial Library Save producer, capped at 10 commits
per second. Each workload permits at most 2000 new progress units and 1000 Saves.
These are stress limits, not the normal worker's heartbeat or flush cadence.
Progress must pass the real typed claim/message/acknowledgement path and SQL
commit; a duplicate acknowledgement cannot count as a new write. The separate
worker receives no SQL path, connection, descriptor or module capability. Its
content-read counters measure a finite private owned byte source, keep totals
unknown and confer no publication or integrity-success claim. Library writes use
the same database owner and returned resource versions. The admitted job's intent,
policy/version and resolved identity must remain frozen despite those edits.

This qualifies the warm-read profile. After the real worker has claimed its
attempt and registered its capability, perform the declared finite warmup through
ordinary service or authenticated HTTP requests while native progress and Saves
remain paused. Keep the same server, owner, visibility context, importer and source
phase. Start both native producers before measured requests begin. Report warmup
outcomes separately; none of their activity counts toward measured overlap.
HTTP warmup and measurement use separate load-driver processes against the same
server cache. No cache data or credential cohort is injected or pinned.

Uncached technical queries can still exceed the one-second SQL budget during
native write activity and return `HFAPI005`/HTTP503. A passing warm profile does
not establish successful first misses after a new query, generation, credential
cohort or eviction. Retain those failed diagnostics and all earlier failed runs;
do not relabel their measured failures as warmup. Every measured request in a new
qualification still counts, including any miss or failure.

Qualification requires at least 6000 measured read attempts per workload and 20
concurrent reader workers. Each measured workload must overlap the producers for
at least 10 seconds and contain at least 150 newly committed progress rows and
75 committed resource Saves inside that exact read interval. Record command acknowledgements separately from
SQL commits and reconcile native sequences/counters and resource version/audit
deltas. Producer errors, missing requests, insufficient overlap, unmet minima or
an undrained owner fail the pressure assessment; do not relabel a short or idle
run as a passing concurrent workload. Record writer/commit latency, WAL growth and
CPU/RSS alongside read distributions.
If successful reads finish before the minimum overlap, use a fresh corpus with
a larger `--samples` value while retaining the same limits and write rates.

Workloads and boundaries can require different attempt counts to obtain sufficient
committed writes. Declare all fixed counts before starting. Use repeated
`--workload-samples NAME=COUNT` for common overrides, where `NAME` is `library`,
`library_technical`, `detail` or `files`; `--samples` remains the fallback. Optional
`--service-workload-samples NAME=COUNT` and `--http-workload-samples NAME=COUNT`
override that common count for the named boundary only. Each boundary's resolved
map applies unchanged to its healthy and source-blocked phases. The service and
HTTP maps may differ; neither boundary can satisfy the other's requirements.

Both complete maps are validated before creating or seeding a fixture. Counts
remain within1..100000, with at least6000 per workload and boundary in pressure
mode. An unused lower fallback is permitted only when every effective boundary
count meets that floor. Results retain raw requested overrides, the legacy common
`samples_by_workload` map and both complete `samples_by_boundary` maps. Check exact
requested, completed and client/server timing counts against each declaration.
Legacy artifacts without boundary maps retain their common-map or scalar meaning;
a malformed present map fails assessment and never falls back to another map.

Choose counts from retained prior runs, accounting for each boundary's actual
throughput and the unchanged2000/1000 producer ceilings. Every individual measured
window still needs all read, concurrency, overlap and actual committed-write minima.
Reaching a ceiling aborts qualification; an idle producer tail cannot qualify a
longer measurement. Do not pace requests, extend a running class until it passes
or remove earlier attempts. A new declared geometry requires fresh corpora and
retains all prior failed runs, original latency/error/source/budget checks, reader
limits, write rates and ceilings. Outage ratios compare the same declared workload
within a boundary; counts or timings from different boundaries are never pooled.

The pressure service stress uses 20 actual reader workers and an explicit
24-slot SQL reader limit, reserving four slots for controller/report/configuration
reads. The default service benchmark retains its 20-slot limit. These direct
service profiles bypass the production admission pool and remain diagnostic;
authenticated HTTP keeps the production eight-reader/four-worker defaults.
Pressure mode uses
fresh owned corpora and job/worker lifetimes for those separate boundaries. Ending
a measurement preserves truthful partial/needs-attention evidence and joins its
actual producer; it does not invent a successful result or recover an uncertain
slot to start another workload. Source-denial and blocked-collector phases remain
required. The existing 200/100 ms HTTP p95 targets and 1.25 outage-ratio limit below
are unchanged. This is owned source qualification, not a production or NFS benchmark.

The producer follows the normal worker's bounded three-attempt report policy and
retries the exact pending frame. A refused Save retains its original expected
version; a lost result never authorizes a fresh version or duplicate commit.
Retain safe failure codes and timing separately from acknowledged/committed work.
Producer failure stops new read attempts, drains work already in flight and
records the actual partial count. An aborted class cannot satisfy qualification.

## Read the result

Open `results.json` in the new workspace. Check its `assessment` together with the
request errors, warmup failures, source-denial counts and actual concurrency/import
activity. `full_scale_measured` requires the large corpus and measured sample count
at both boundaries. `measured_checks_passed` reflects the recorded checks.
Exit status 1 preserves a failed result for diagnosis.

Latency acceptance uses server-side HTTP durations with the production metadata
pool and SQL-reader defaults. The targets are p95 Library including facets at most
200 ms, detail/files at most 100 ms and an outage p95 ratio at most 1.25. The
separate 20-call service stress uses an explicit 20-reader SQL limit and bypasses
the server admission pool; optional native pressure reserves four additional
control slots as described above. Its timings and ratios are diagnostic. Correctness,
counts, concurrency, source denial and resource bounds remain checked at both
boundaries. Client roundtrip timing includes its connection and decoding work.

Distributions include every measured attempt. SQL statement/row/byte counts, returned bytes,
cache hits/misses, request fan-out, writer pressure/latency, CPU/RSS and WAL growth
explain the timing. Compare server-handler and client-roundtrip times explicitly.

Completed per-attempt history may use immutable byte-backed storage between
classes. Freeze it only after that class's requests and importer have stopped and,
in pressure mode, both native producers are paused; finish before the next
class starts its importer or warmup. Keep the current class's driver, timings,
ordinary warmup, native writes, limits and guards unchanged. Do not tune or force
the garbage collector to obtain a passing measurement.

Every checkpoint and final `results.json` must still contain the same ordered
JSON record arrays, including all actual ordinals, timings, returned bytes,
facts and errors from successful, failed and partial attempts. Freezing must not
filter, reorder, resample or recompute those observations. The internal completed
history is explicitly immutable. It exposes its count and named detached
snapshots, without presenting mutable list or sequence behavior.

Preserve the original JSON normalization at the proven quiescent packing boundary,
then retain canonical encoded arrays. Checkpoint serialization embeds those arrays
directly, without decoding completed records. The named detached snapshot remains
available for explicit inspection; checkpoint writing does not invoke it.

The existing warmup checkpoint still runs while its importer is active and native
producers are paused; measured requests have not begun. Importer errors still fail
qualification. Do not move or suppress the checkpoint, extend a window or pace
requests to hide serialization work. Record the retained encoded byte count,
storage policy and packing boundary separately from measured intervals. Keep all
earlier failed artifacts and their source pins; a smaller harness footprint or a
decoder-free writer does not establish the cause of an earlier failure.

Result reuse covers Library, search, facets, repository detail, variants and exact
manifest header/file/dependency pages. Opaque keys bind controller/generation,
authenticated visibility scope and the exact normalized query/page. Every request
opens a current SQL snapshot before lookup. A hit receives fresh health, observation
and continuation metadata and repeats visibility and response-budget checks.
Health, capacity and estimates use their independent SQL reads. Result reuse admits
successful reads only.

The controller retains at most 128 immutable entries, 16 MiB encoded total and
1 MiB per entry. These compact UTF-8 accounting limits include retained metadata.
Python heap usage includes additional object overhead. Each entry also records its exact compact ASCII
JSON payload size. Response budgeting combines
that size with the fresh wrapper, including Unicode escaping. Include cold misses
and hit rates when interpreting warm timings. Evaluate uncached SQL deadlines and
latency separately.

For ordinary sized hits, REST reuses that exact data-size proof after copying
admitted immutable JSON data into its owned response. It preflights fresh wrapper metadata and checks the native
encoder's final length against the combined proof. Cache misses use a complete
response preflight. Both paths check the credential registry through delivery.

Admission can also retain a positive sanitization certificate for the immutable
payload. A current raw-registry capture permits checking fresh wrapper metadata
on the hit. An absent or expired certificate requires the complete sanitization
predicate. New credential knowledge invalidates that certificate independently
of byte-size reuse.

## Investigate a regression

Use `--early` on a fresh workspace to capture the first query attempts and actual
plans before a full run. A smaller `--repositories` value supports diagnostics.
`--skip-http` selects the service-only diagnostic boundary. These modes retain
their reduced scope in the artifact.

Inspect the Library query plan for a generation-wide dataset-format scan repeated
for each page row. Page enrichment and format facets share a visible-format
relation materialized once within that SQL statement. Its publication joins,
visibility and global coverage must stay intact; it introduces no persistent
cache or new freshness rule.

For a target-qualified catalog detail or model variants request, inspect the
archived placement and current Library lookups. The placement seek should use
the selected generation, archived state and repository key together. The
Library head should use the same repository key, including for a configured
repository with no observed copy.

Connection-local predicate reuse and generation-keyed catalog reuse have different
lifetimes. Scalar/JSON visibility decisions expire with their read lease. Predicate
reuse keeps raw-text and structured-JSON checks separate and lazy. An eligibility
check cannot substitute a structured-JSON result for its raw-text proof or force
parsing that its original fast path would skip. The ASCII JSON memo retains its
existing 64-entry/two-MiB key bound and snapshot lifetime.

Successful read-only connections can retain setup/prepared state within the configured reader
ceiling, with a fresh transaction and visibility cohort for each lease. A cold
checkout waits within its existing lease deadline. The oldest waiter may borrow
a returned reader while one other thread opens and qualifies a new connection.
New callers queue behind earlier waiters. Granted queries run independently. A warm
storage-qualified Library page reads its selected health, destination and intent
witness in one prepared statement. Each storage visibility decision uses the
current request's cohort.
Reusable slices retain immutable facts while each new observation can report stale
or unavailable storage. A changed visibility cohort or catalog generation changes
the result key. A newly registered raw credential also invalidates in-flight REST
presentation, including case variants with the same search-visibility cohort.
Health, capacity and estimates follow their own current SQL reads.

The cold-file probe records exact owned file identities, `fdatasync`, advisory
eviction and Linux `mincore` residency before/after. It measures kernel-cold startup,
then repeats eviction after startup before the same owner's first query. Startup
checks and retained SQLite pager pages are recorded separately from kernel file
residency. Each verified phase requires zero resident pages for every selected
DB/WAL file. Device caches and the virtual disk's physical backing remain separately
reported limitations. The probe acts only on its owned files.

Use the [isolated storage fixture](development.md#isolate-indexed-reads-from-storage)
for the real 60-second missed-hint window and private read-only mount proof.
Use the [indexed browser fixture](development.md#indexed-browsing-fixture) with
`--large-catalog` for production-built browsing over the large projection.
The [read-index runbook](database-operations.md) covers freshness, failures,
preservation, backup/reopen and profile rollback.

## Storage-qualified collection

A controller serving database storage targets uses one background archive source
slot for the adopted original and the registered managed targets. Each target has
its own catalog selection, source health and retry schedule. A blocked call holds
the slot until it exits, including across a service lifespan. Its late result
cannot advance any selection. Other selected metadata remains available from
SQLite with its own observation times. Waiting sources can age past the freshness
window. A registered target without a successful scan has unknown coverage.

The managed collector binds an existing archive-root view to the protected
specification, actual NFS source, recorded physical owner and sentinel. The
collector checks the reading namespace and file descriptor before and after the
bounded inventory. It reads through the existing metadata capability on a
qualified writable NFS leaf or a locally read-only view of that leaf. A published-only
consumer export cannot provide private journal and verification records. The stock
rootless service projects only the original archive. A missing or unqualified managed
mount preserves last-known rows and does not start a mount or change execution admission.

A native API with a private network namespace can receive the host NFS volume
table through the same system-manager read-only file projection as the native
verifier. Bind `/proc/1/net/nfsfs/volumes` to
`/etc/hfcache/storage-provider/kernel/nfs-volumes`. The collector qualifies
the exact procfs mount and file descriptor in its own mount namespace. Linux
may report shared and master propagation groups on this read-only regular
file. The collector rechecks the complete mount record, including those groups. The kernel
volume must match the held NFS superblock's device, endpoint and full registered
filesystem ID. A missing match leaves the managed source unavailable.

Library, search, facets, manifest file pages and publication-pinned catalog
detail share the indexed reader's bounded in-memory cache. Each request first
reads its target observations and any applicable Library version history from
SQLite. Exact file and detail hits also resolve the publication locator on the
selected target in that transaction. Named Files and publication-pinned Detail read target health and exact membership
in one indexed statement. Detail requires the requested publication to be retained. Missing membership preserves the
target observation. Each projected health row and each present locator is charged
separately against the row and byte budgets. The fixed locator SQL can reuse native
preparation alongside the health SELECT. Each lookup still checks the full
locator against the request's captured visibility cohort. A saved page can be reused only for the
same reader visibility, request, page position and selected observations. A collection
that advances the observation time or a provider outage requires a fresh page
even when publication membership is unchanged. Qualified REST responses use the
same data-size and sanitization checks described above. The fresh metadata check
includes the selected targets and any publication locator. The cache can also
retain encoded Library, exact Files or publication-pinned Detail data if both cache limits leave room
for the additional bytes. A qualified REST hit can then seal the fresh wrapper
with those bytes. Each exact response includes its fresh, visibility-checked locator. Its
sanitization proof must still be current. MCP continues to receive typed data.
