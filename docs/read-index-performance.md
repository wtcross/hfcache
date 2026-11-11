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
the server admission pool. Its timings and ratios are diagnostic. Correctness,
counts, concurrency, source denial and resource bounds remain checked at both
boundaries. Client roundtrip timing includes its connection and decoding work.

Distributions include every measured attempt. SQL statement/row/byte counts, returned bytes,
cache hits/misses, request fan-out, writer pressure/latency, CPU/RSS and WAL growth
explain the timing. Compare server-handler and client-roundtrip times explicitly.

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

REST reuses that exact data-size proof after copying admitted immutable JSON data
into its owned response. It preflights fresh wrapper metadata and checks the native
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

Connection-local predicate reuse and generation-keyed catalog reuse have different
lifetimes. Scalar/JSON visibility decisions expire with their read lease. Successful
read-only connections can retain setup/prepared state within the configured reader
ceiling, with a fresh transaction and visibility functions for each lease.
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
