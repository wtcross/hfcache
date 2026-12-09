# Development and validation

## Set up once

Use the pinned Python and `uv.lock`. Install both optional transport extras for
the complete offline suite; expected result is a locked environment with the
reader, server and MCP test dependencies available:

```bash
uv sync --locked --extra server --extra mcp
```

The base reader uses `uv sync --locked --no-dev`; a REST-only writer selects
`--extra server`, and an MCP-enabled writer selects both extras. These
installation profiles do not change the complete test-collection requirement
above. Host bootstrap helpers support Python 3.12; the application uses the
pinned 3.14 line. See the [script reference](scripts.md) for each helper’s
dependencies and effects.

## Focused contributor checks

Start with the smallest check that exercises the changed behavior. Use the
same locked environment for every command; a focused pass is useful feedback,
not a substitute for the repository gate.

| Change | Focused command | Expected result |
| --- | --- | --- |
| Documentation, links or catalog | `uv run --locked --extra server --extra mcp python scripts/check-docs.py` | No diagnostics; the final line reports the audited document and helper counts. |
| Python unit or API behavior | `uv run --locked --extra server --extra mcp pytest tests/unit/test_<area>.py -q` | The named tests pass without live Hub, NFS or build markers. |
| Python style or types | `uv run --locked --extra server --extra mcp ruff check <paths>` and `ruff format --check <paths>`; `pyrefly check` | No lint, formatting or type diagnostics. |
| Browser source behavior | `pnpm --dir web run test:unit` (or the nearest package script in [web/package.json](../web/package.json)) | The selected web tests pass; this does not establish installed Caddy/API acceptance. |

Run `scripts/check.sh` once after the focused checks are clean. Do not run it
again immediately followed by a stronger variant: each later full-gate option
below includes the earlier backend checks.

## Full gate alternatives

Choose the one alternative that matches the change and the evidence needed:

| Change | Command | What it proves |
| --- | --- | --- |
| Backend, documentation, CLI or unit behavior | `scripts/check.sh` | Lock, format, lint, types, documentation, offline tests, build and locked wheel installations. |
| Browser source or web contract change | `scripts/check.sh --require-web` | The backend gate plus frozen web install, generated contracts, lint/types, unit/component tests, production build and source browser workflows through owned Caddy/TLS/Basic and SQLite. |
| Final source tree or release candidate | `scripts/check.sh --require-web --with-build` | The web gate plus isolated wheel-install smoke tests; use this as the final tree check when web fixtures are affected. |
| Optional installed shared-Caddy acceptance | `scripts/check.sh --with-web-functional` | The required web gate plus the explicit protected functional manifest and installed application/native/rootless profiles. |

The provider-neutral gate checks the lock, synchronizes the locked environment,
checks Ruff formatting and lint, checks Pyrefly types, validates documentation,
runs offline pytest, builds the distribution and smoke-installs locked base,
server and server-plus-MCP wheels. `--with-build` adds isolated wheel-install
tests. For a disconnected builder, first [qualify the wheel resolver cache](#offline-wheel-installation).
The current browser workspace is validated through the required web checks below.

`--require-web` first requires the web package manifest, frozen pnpm lock,
TypeScript configuration, Node, pnpm, Caddy, NSS `certutil` and OpenSSL. It
checks the authoritative Python contract export after locked Python
synchronization, then retains every backend check above. Its web stage runs
frozen installation, then `check:wire`, lint, types, deliberately invalid
strictness fixtures, `test:auth-sandbox`, `test:functional-metadata`, unit
tests, component tests, a production build, the built source-fixture browser
workflows and an actual 200% Chromium zoom workflow in that order. The zoom
workflow uses a temporary owned profile and extension with the provisioned full
Chromium binary; it confirms browser zoom through the browser API and closes
its exact owned process. It changes no product read bound, persistent preference
or user browser profile. The real API React read fixture follows those checks,
then the indexed Library and repository workflow runs through owned Caddy/TLS
and actual API Basic authentication at both URL prefixes. Provision Caddy and
NSS `certutil` on PATH, or select their absolute executable paths with
`HFCACHE_WEB_INDEXED_CADDY` and `HFCACHE_WEB_INDEXED_CERTUTIL`. Keep the
provisioned Chromium cache available through `PLAYWRIGHT_BROWSERS_PATH`. These
tools are validation prerequisites. Any failed stage or missing required
browser fails the gate. Backend-only mode prints an explicit web omission; that
result does not validate the web interface.

The full source gate and installed workflow acceptance are separate requirements.
The preliminary browser smoke does not establish real Caddy authentication, API,
worker, helper or installed native/rootless behavior. Exercise those boundaries
against the selected built release as described below.

`--with-web-functional` is an optional instrumented diagnostic. It implies
`--require-web` and invokes the existing runner with all profiles and `--final`;
its strict case, cell, fixture and proof validators are unchanged. Set
`HFCACHE_WEB_FUNCTIONAL_MANIFEST` to the explicit absolute protected fixture
manifest path; there is no ambient fixture discovery or credential environment
input. Missing provisioned prerequisites fail before the source gate. Direct
installed acceptance does not claim that this optional command passed.

Application safety checks raise exceptions instead of relying on assertions.
Keep durable-format golden fixtures and checkpoint-contract tests synchronized
with their contracts. Specialized test dependencies require a concrete test
that cannot be expressed cleanly with pytest fixtures and deterministic doubles.

### Offline wheel installation

The clean-install test resolves the dependencies declared by the built wheel.
The locked development environment can work even when the offline resolver
lacks registry metadata. During provisioning, use the builder's registry,
cache and Python 3.14 to install the wheel with the locked base versions.
Then install it into a second empty environment with networking disabled.

```bash
wheel_check_dir=$(mktemp -d)
uv build --wheel --out-dir "$wheel_check_dir"
uv export --locked --no-dev --no-emit-project --no-hashes \
  --format requirements-txt --output-file "$wheel_check_dir/base.txt" >/dev/null
uv venv --python 3.14 "$wheel_check_dir/provision"
UV_OFFLINE=0 uv pip install --python "$wheel_check_dir/provision/bin/python" \
  --constraint "$wheel_check_dir/base.txt" "$wheel_check_dir"/hfcache-*.whl
uv venv --offline --python 3.14 "$wheel_check_dir/verify"
uv pip install --offline --python "$wheel_check_dir/verify/bin/python" \
  "$wheel_check_dir"/hfcache-*.whl
uv pip check --offline --python "$wheel_check_dir/verify/bin/python"
```

The second installation exercises the same resolver path as the full
gate's wheel smoke. A failed smoke log includes the installer's diagnostics.

## Web workspace

The web interface has a separate [web package](../web/package.json)
and frozen [pnpm lock](../web/pnpm-lock.yaml). Node and pnpm are build/test
tools only. Base Python wheel builds and reader/server installations do not
invoke Node or install frontend dependencies. Production serving remains owned
by the application behind its existing Caddy endpoint; the preliminary test
server is an owned loopback fixture only.

| Tool | Selected version |
| --- | --- |
| Node / pnpm | `24.18.1` / `11.18.0` |
| React / React DOM | `18.3.1` |
| React Markdown / remark-gfm / rehype-sanitize | `10.1.0` / `4.0.1` / `6.0.0` |
| TypeScript | `6.0.3` |
| Vite / React plugin | `8.3.4` / `6.1.2` |
| ESLint / JavaScript rules / typescript-eslint | `10.13.0` / `10.0.1` / `8.63.0` |
| Vitest / V8 coverage | `5.0.5` |
| React Testing Library / user-event / jsdom | `16.3.3` / `14.6.8` / `30.1.3` |
| Playwright | `1.64.1` |
| axe Playwright integration / axe-core | `4.14.0` |
| Prettier | `3.9.10` |

[Decision155](adr/decision-155.md) records the bundled Markdown/GFM/sanitizer
selection and its closed rendering/work policy. Provision and audit its exact
closure explicitly before offline validation; source strings cannot request
plugins or network-loaded dependencies. Markdown is lazy-loaded; deployment
still needs no Node. The package manifest and lock contain the complete
direct/transitive selection.
The workspace enables strict engine and peer checks; incompatible Node/pnpm
versions and unresolved peer requirements fail installation.
Keep the [license inventory](../web/dependencies/licenses.json) and
[third-party notices](../web/THIRD_PARTY_NOTICES.txt) synchronized with changes;
browser libraries become shipped static assets, while lint/test/browser tools
remain development dependencies. Preserve the LGPL notices for retained adapted
code. The application-owned recovery registry is a local LGPL-2.1-or-later
adaptation. Its reviewed local-source provenance and full LGPL text are included
in the shipped notices; the workspace license is `(MIT AND LGPL-2.1-or-later)`.
This adds no npm package or separate runtime bridge. The npm closure retains
reviewed package-specific licenses: MIT packages and the exact ISC-licensed `@ungap/structured-clone@1.4.0`
are recorded with full texts in the inventory and shipped notices.
After changing the lock, refresh the inventory explicitly with
`pnpm --dir web exec node scripts/licenses.ts --refresh`. This contacts the
registry for exact locked versions, including optional packages for other
platforms, and retains actual bundled license texts. Review the resulting
inventory and notices. `pnpm --dir web run licenses` checks their frozen-lock
binding offline; the production build also performs that check.
Generated Unicode data has its own [reviewed source record](../web/dependencies/unicode.json)
and [Unicode license](../web/dependencies/UNICODE-LICENSE.txt), separate from the
npm package inventory. `pnpm --dir web exec node scripts/licenses.ts --refresh-notices`
rebuilds notices offline from already reviewed package/data inputs; it does not
refresh the registry inventory or approve changed Unicode data.

Provision dependencies explicitly before running offline validation. From the
repository root, run frozen installation twice to check that the resolved lock
remains unchanged, then provision the pinned preliminary Chromium binary into
the owned web cache:

```bash
pnpm --dir web install --frozen-lockfile
pnpm --dir web install --frozen-lockfile
PLAYWRIGHT_BROWSERS_PATH="$PWD/web/.cache/ms-playwright" pnpm --dir web exec playwright install chromium
```

Browser provisioning downloads test dependencies; validation never downloads a
missing browser or invokes a system dependency installer. Missing host libraries
are a prerequisite failure to resolve in a suitable owned test environment.
Keep browser caches, coverage, traces and build output in ignored web artifact
directories: `web/.cache/`, `web/coverage/`, `web/.artifacts/` and `web/dist/`.
The documentation checker excludes these exact generated roots while continuing
to check web source guides. Do not commit dependency trees, `dist/` or private
browser profiles.

For the complete strict gate, use an idle Linux builder with the system
Python 3.12, locked project interpreter, OpenSSL, `setpriv`, Caddy and NSS
tools. After frozen dependency and browser provisioning, run
`bash scripts/check-source-environment.sh /short/owned/p`. Supply an unused
absolute pytest base whose parent already exists. The probe starts both
locked Chromium executables from the checkout's `web/.cache/ms-playwright`
and from `PLAYWRIGHT_BROWSERS_PATH` if different. The direct-read fixture
requires the checkout-relative location even when the other fixtures use a
selected cache. Keep the indexed runtime parent short enough for Chromium's
Unix sockets. Compare `df` bytes and free inodes for each filesystem with the
working set of a complete previous run, leaving room for build, browser and
retained failure output. The probe reports current load for this check.

Set `PYTEST_ADDOPTS=--basetemp=/short/owned/p` using that fresh local path.
To reclaim passing test directories during a long run, append
`-o tmp_path_retention_policy=failed` to `PYTEST_ADDOPTS`. The shared
`monkeypatch` fixture restores filesystem and descriptor fault injections
before pytest removes the test directory. Keep the failed directories
with the invocation log.
For a constrained CPU allocation `VITEST_MAX_WORKERS=2` limits component
workers. To qualify a worker count, run `pnpm --dir web run test:component`
with the full coverage inventory and inspect both the per-test and combined
subprocess results. Sample delivered CPU during that command, including
guest steal time on a virtual machine. An idle sample before startup measures
only that interval. Run `scripts/check.sh --require-web --with-build` and retain its
complete log, exit status, tree and material environment. A failure before a
later stage leaves that stage untested in that invocation.

For a component that opens a repository asynchronously, the mounted component's
original read promise identifies when its initial evidence has settled. Hold
the fixture transport response to assert the loading screen, then release it
and join that promise before checking the published view.

For an inherited-listener test failure, the child reports its last startup
phase before the client sends its first request. `I` means the interpreter
entered the fixture, `S` means server imports finished, and `R` means the
real server completed listener startup. Preserve that phase and the child
output when investigating a missed deadline.

Run individual stages with:

```bash
pnpm --dir web run lint
pnpm --dir web run typecheck
uv run --locked --extra server --extra mcp python scripts/export-web-contracts.py --check
pnpm --dir web run check:wire
pnpm --dir web run test:strict-fixtures
pnpm --dir web run test:unit
pnpm --dir web run test:component
pnpm --dir web run build
pnpm --dir web run test:browser
pnpm --dir web run test:library-zoom
uv run --locked --extra server --extra mcp python scripts/check-web-read-fixture.py
scripts/check.sh --require-web
```

Strict fixtures must demonstrate that unsafe assignments and deliberately invalid
TypeScript fail validation. Unit/component coverage includes all new source and
requires at least 90% lines and 85% branches. `test:unit` runs the isolated utility
project; `test:component` runs both projects together with enforced coverage.
The existing Python coverage policy is unchanged. Component fixtures may control
their own external boundaries, but
cannot establish authenticated or installed behavior.

Required test wrappers reject empty, skipped, pending, todo or inconsistent
reports. Vitest allows 10 seconds per test with zero retries. The wrapper allows
120 seconds for the unit-only subprocess and 240 seconds for the combined
coverage subprocess. A timeout fails even if the child leaves a positive report
and exits zero. Browser reports must show one passing execution per test.
Each run retains its evidence under `web/.artifacts/unit-*/`,
`component-*/` or `browser-*/`; retain failed reports and screenshots when
investigating a later passing run.
Component coverage is retained in each run's `component-*/coverage/` directory,
so a later run cannot overwrite its coverage evidence.

`test:browser` exercises the production-built startup refusal and inert fallback
in pinned Chromium on an owned loopback fixture, with desktop/mobile axe scans
and a keyboard-accessible reload link. No successful bootstrap or connected
domain values are fabricated: one route returns no bootstrap, and another
deliberately lacks its main JavaScript chunk. Both must preserve useful HTML
without mounting the authenticated application. There is no archive or
credential request.
The wrapper owns the sandboxed Chromium process and loopback listeners, closes
them on success or failure and waits for the exact browser process to exit.
Failed or timed-out cleanup fails the check; preserve its evidence for diagnosis.
Missing browser prerequisites fail rather than skip. This preliminary smoke does
not replace the later Chromium, Firefox and WebKit workflows through real Caddy
and installed native/rootless services. See [UI availability](web-ui/README.md)
for the current user-facing status.

### Clean backend/UI/helper release construction

Use [build-web-release.py](../scripts/build-web-release.py) from a clean worktree
at the exact reviewed commit, preferably a detached build worktree. Keep output
outside that worktree on local storage, and run as the login builder:

```bash
uv run --locked --extra server --extra mcp python scripts/build-web-release.py \
  --output /var/tmp/hfcache-web-release
```

The output directory must be new. The builder freezes `SOURCE_DATE_EPOCH` to the
commit time, runs locked Python/frozen pnpm installation, builds a wheel/source
distribution and UI, validates the original Python UI schema, then repeats the UI
build and compares the manifest and every member byte. Dirty source or source
changes during construction refuse. It captures the committed source into
`source/` and artifacts into `wheels/`, `ui/` and `host-helper/`, with build logs
and canonical `web-release.json`. Keep the printed index/UI-manifest SHA256 values
with the release inventory. Failed output remains for diagnosis; use a new
directory for another attempt.

The existing UI manifest binds the prebundle input snapshot, application/wire/UI
schema, frozen pnpm lock, exact Node/pnpm/TypeScript/Vite versions and shipped
license inventory/notices. The outer release index binds the committed source,
backend artifacts, complete UI and fixed protected-helper closure. This build
does not read credentials or the archive, access managers/containers, select
`current` or activate a policy. Normal `uv build` and base/server/server+MCP wheel
installation remain Node-independent.

Native staging requires both `--web-release` and `--web-release-sha256` with
`HFCACHE_SOURCE` set to the captured source. Rootless app image construction uses
both `--web-assets` and `--web-manifest-sha256`; static assets join the existing
pinned UBI 10 micro API image. Its foundation probe checks actual ordered base
ancestry, image size and runtime tool absence. Image recipes/labels, dirty
fixtures and component tests do not establish clean-release or installed browser
acceptance. See the [operator procedure](web-ui/deployment.md#build-and-select-a-clean-release)
for explicit optional enablement, Basic provisioning and separate host-helper
installation. Use the documented owned functional manifest and all three engines
for installed acceptance; no source build grants production rollout authority.

### Generated browser contracts

The browser's wire boundary is generated from the Python public models and the
precise [route registry](../src/hfcache/wire_registry.py), including payloads
that the generic OpenAPI Envelope cannot describe. The
[exporter](../scripts/export-web-contracts.py) reads code/models only; it never
starts the application, loads installed policy or accesses an archive. Its
schema IR is committed at `web/src/wire/contracts.json`; the exporter also writes
its sibling `unicode-data.json`. The TypeScript generator produces
`web/src/wire/generated.ts`. Check mode is the default and writes nothing.

The installed wire identity covers the complete modules in `wire_audit.AUDITED_SOURCES`.
When a pinned module changes, review its validators, serializers and semantic
helpers before updating its digest. An internal ownership check can change the
backend and browser source digests while producing identical public definitions.
After reviewing a module, DTO or semantic rule change, regenerate both outputs
and run the independent wire tests.

```bash
uv run --locked --extra server --extra mcp python scripts/export-web-contracts.py --write
pnpm --dir web run generate:wire
uv run --locked --extra server --extra mcp python scripts/export-web-contracts.py --check
pnpm --dir web run check:wire
pnpm --dir web run test:unit
pnpm --dir web run test:component
```

Unknown schema constructs, validators and serializers refuse export. Reviewing a
new semantic hook includes its TypeScript implementation and independent negative
fixtures; updating a hash alone is insufficient. Outputs require serialized
fields rather than fill Python defaults. Inputs preserve omission versus null.
Array bounds are checked against authoritative tuple fields, and numeric bounds
remain decimal strings until checked. The runtime reconstructs typed values from
unknown input and checks named semantic/cross-response rules. It never asserts
that arbitrary JSON is a domain payload.

Native JSON reviver source context is a browser prerequisite. Exact raw integer
tokens are checked before Number conversion; unsupported source context, duplicate
decoded keys, malformed UTF-8, lone surrogates, excessive work or unsafe integers
produce a classified protocol failure. The [API reference](api.md#browser-wire-boundary)
lists the independent browser byte/work ceilings. Do not add a rounded-number or
unchecked JSON.parse fallback to support an older engine.

Indexed Library loads use the composed v2 Library response through the shared
query store. Legacy profiles compose their existing typed GETs. Both paths
retain the selected profile and observation scope across explicit pages.
Its bounded filter fragments stay under the fixed shell route; only allowlisted
catalog predicates enter API query strings. Preserve raw bounded Unicode search
for server matching, exact repository type/ID joins, full publication-qualified
size facts, complete coverage and explicit page/facet extent. An unavailable or
stale join is not zero, a global total or permission to issue another request
without a bound. Dataset changes must visibly clear model-only filters.

Independent Library fixtures should exercise configured disabled/unpublished and
unmanaged archived repositories, identical IDs across types, historical tags,
same-variant conjunction, incomplete zero-known-match results, changed current
pairs and curation-only stale cursors. Three-browser installed workflows must
follow the [human guide](web-ui/library.md) through the real Caddy/API, including
filter bookmarks and explicit paging, while retaining network/closure proof.
Design-reference screenshots and synthetic fixture labels are illustrative;
they are never measurements or installed acceptance by themselves. No hidden
all-page collector, writer/Hub dispatch or runtime dependency accompanies this
composition.

Path collision rules use the pinned Python Unicode 16 authority, even when an
engine carries a newer Unicode release. The [pure table exporter](../src/hfcache/wire_unicode.py)
and browser NFC/full-casefold implementation retain the archive's exact rules.
Python printability uses pinned exclusion ranges too, so newer engine assignments
cannot broaden compatibility-only request validation.
Official Unicode normalization and full/common casefold vectors are preserved
byte-for-byte in compressed fixtures under `tests/fixtures/unicode16/`, with
source URLs, hashes and licensing. Their tests run offline. The generated JSON
artifacts keep their canonical exporter format rather than Prettier formatting;
source checking and regeneration drift still apply. Updating Python's Unicode
version requires explicit table/semantic/license review and conformance tests.

The [real API read fixture](../scripts/check-web-read-fixture.py) compiles a
test-only entry importing the actual React component/client, starts the real
application on an owned loopback socket and runs sandboxed Chromium. It uses only
generated private credentials and synthetic local state. Version, capabilities,
status and genuine failed inspection/API-problem responses cross the real service
boundary. A finite query-pool scenario runs 100 refresh/handle cycles through the
actual typed client, query store, shared two-read coordinator and encoded-retention
budget. Delayed genuine service replies expose their real headers before body
delivery; cancellation and authority retirement then prove late-body fencing.
Explicit post-service faults check unknown schema, oversize and unsafe-integer
refusal; those negative faults do not replace the real-route positives. Encoded
retention observations measure neither browser heap nor installed route churn.
The fixture
retains unique logs, source/artifact identities and browser reports under
`.scratch/`; it observes exact browser/API shutdown. A caller-supplied workspace
must be a new owned descendant of `.scratch/`. Missing prerequisites or uncertain
drain fail. No dependencies download during validation.

The required web gate runs Python export drift before backend validation, checks
TypeScript generation after frozen install and runs the real read fixture after
the preliminary built-shell smoke. This fixture uses temporary test routing
before normal authenticated static serving. It establishes the wire/presentation
boundary only; it does not replace same-Caddy/TLS, Basic or installed native/
rootless acceptance. The [troubleshooting guide](web-ui/troubleshooting.md)
explains the visible read states.

### Indexed browsing fixture

Run the [indexed browser fixture](../scripts/check-web-indexed-fixture.py) with
the locked development environment after provisioning Caddy, NSS `certutil`,
OpenSSL and Chromium. It builds the production UI and starts real SQLite/API
and Caddy instances using generated private credentials and an owned synthetic
archive. Both root and `/management` workflows cover initial import, a complete
catalog, incomplete metadata, exact publication files, blocked reconciliation,
auth retirement, keyboard navigation, accessibility and actual 200% zoom at
320 CSS pixels. Ordinary Library transitions must issue one composed GET.

```bash
uv run --locked --extra server --extra mcp python scripts/check-web-indexed-fixture.py \
  --caddy /absolute/path/to/caddy --certutil /absolute/path/to/certutil \
  --browser-cache /absolute/path/to/provisioned/playwright
```

The fixture creates private TLS trust only in its owned browser home. Request
tripwires reject archive and Hub access outside the background collector. It
retains source/build identities, browser reports, request counts and exact
process/source drain evidence under a new `.scratch/` workspace. A deep checkout
can select an existing short local directory with `--runtime-parent` or gate
variable `HFCACHE_WEB_INDEXED_RUNTIME_PARENT`. The runner creates and removes
only its positively owned temporary leaf there. This avoids the Unix-socket
pathname limit for Chromium's profile. Help is side-effect-free.

This source-level fixture establishes owned browsing acceptance. Installed
native/rootless and production rollout actions follow their existing separately
authorized procedures.

Use `--large-catalog` for the additional production-built browser journey over
10000 synthetic repository records and more than one million file rows. It seeds
validated metadata through the application's existing writer while the actual
collector remains blocked. The browser retains stale/incomplete status and exact
publication evidence. The generated payload files are represented by metadata in
this fixture. Corpus counts and validation provenance accompany its browser proof.
An initial cold Library query can reach its SQL deadline. The large-catalog
journey checks the visible HFAPI005 refusal and absent rows, then exercises
explicit **Refresh library** recovery with at most three total attempts. Every
attempt is retained. Successful stale data and the remaining browsing, request
count, authorization and accessibility assertions still have to pass.

### Isolate indexed reads from storage

The [namespace fixture](../scripts/check-indexed-isolation.py) exercises actual
REST, reader CLI and all fourteen MCP tools in an independent Linux user/mount
namespace. Provision util-linux `unshare` and `mount` with unprivileged namespace
support, then run from the locked server/MCP environment.

```bash
uv run --locked --extra server --extra mcp python scripts/check-indexed-isolation.py --with-periodic
uv run --locked --extra server --extra mcp python scripts/check-indexed-isolation.py --prefix /management
```

The optional periodic phase measures the real configured 60-second observation
window after an owned configuration edit with zero refresh hints. The child then
covers only its fresh synthetic archive with an empty read-only mount. Requests
must retain exact indexed scope and visible stale status while the source is
physically inaccessible at its configured path. The fixture records timings,
namespace and inode identities, source/request counts and process/thread drain.
The parent archive bytes, inodes and mount namespace are compared after child exit.
Its private child environment contains generated fixture credentials and fixed
loopback proxy settings. Artifacts stay in a new owned `.scratch/` leaf.

### Measure indexed read performance

Follow [Measure indexed browsing](read-index-performance.md) for the large
four-CPU/eight-GiB concurrent workload, cold-file verification and result
interpretation. Smaller diagnostics retain their own scope. Regular unit checks
assert query shape, cache/predicate bounds and accounting without hardware-sensitive
latency thresholds.

When changing indexed result reuse, run the [cache tests](../tests/unit/test_indexed_cache.py)
and [query tests](../tests/unit/test_indexed_queries.py). Reuse is limited to Library,
search, facets, detail, variants and exact manifest header/file/dependency pages.
Every request still reads current SQL health and generation, validates its cursor
and checks visibility and the complete response budget. Cache hits reuse an already
projected immutable payload and its recorded exact ASCII JSON size. They do not
reuse an observation. Uncached queries retain their existing deadline.

The [bounded JSON encoder](../src/hfcache/json_encoding.py) proves compact ASCII
JSON size before allocating the final encoded body. Its [tests](../tests/unit/test_json_encoding.py)
compare native JSON sizes and rejection behavior. Indexed REST captures the raw
credential registry before query execution, seals the body in the metadata worker
and rechecks the capture after encoding and after worker completion. The [API tests](../tests/unit/test_indexed_api.py)
cover late secret registration and immutable delivery. Keep the existing legacy
streaming encoder and MCP's final transport redaction/byte guards intact. See
[decision 167](adr/decision-167.md#bounded-result-reuse-and-delivery) for the design.
The [sanitization equivalence tests](../tests/unit/test_sanitized_json.py) compare
the request-local predicate with canonical copying across generated trees,
the typed wire corpus, registry changes and exceptional inputs.
The [cached body-encoding tests](../tests/unit/test_indexed_body_encoding.py) check
faithful payload copies, exact ASCII size proofs and metadata rejection before
allocation at response-budget boundaries.

### Browser authentication fixture

`uv run --locked --extra server --extra mcp python scripts/check-web-auth-fixture.py --help`
is safe inspection. Running the check requires a separately provisioned disposable
guest and an explicit protected manifest; it never discovers a live installation
or downloads missing dependencies. Run it inside that guest with
`--manifest ABSOLUTE_PROVISIONED_JSON` using the installed-wheel environment.
The manifest binds exact source inventory, wheel/installed package bytes,
private TLS fixture, numeric loopback origins and fixed offline browser launcher.
Provision pinned Node24.18.1 and Playwright1.64.1 package/browser closure first.
Missing engines, wrong ownership/hashes or unsupported trust are failures.

The check runs Chromium, Firefox and WebKit sequentially for root and
`/management` paths. Native `httpCredentials` handles the actual first401 challenge
and retry; page scripts never receive the password. It verifies trusted TLS and
untrusted-CA refusal, authorized same-origin reads/JSON POST and real foreign-origin
form/text/multipart/preflight refusal. No `Authorization` injection, ignored TLS
errors, browser sandbox disablement or network pull establishes acceptance.
Reports retain exact engine versions, case outcomes, artifact identities and
observed browser/API drain. Test passwords remain in memory/owned pipes; do not
enable traces/HAR or record credential headers. The fixed launcher uses rootless
non-root browser tooling entirely inside the owned CentOS guest; any host-network
mode refers only to that guest's isolated loopback. Keep SELinux/seccomp active.

This mandatory authentication subset accompanies the complete source gate.
The required source gate also runs `pnpm --dir web run test:auth-sandbox`, bounded
Node metadata/drain unit tests whose retained TAP must show a positive all-pass
count and zero failures, cancellation, skips or TODOs. Those tests supplement the
actual browser sandbox proof; fabricated process metadata cannot establish it.
The pinned Chromium can rewrite child command lines as lossy process titles,
including truncation immediately after one literal space. Preserve the exact
raw title and its observed-only qualifier. Tokenization may recognize that one
terminal separator; internal or repeated empty tokens, other whitespace,
quotes, backslashes and disabling flags still refuse. A title never reconstructs
original argv or replaces the independent live sandbox/namespace proof.
It proves direct API TLS/authentication; shared-Caddy and complete installed
UI/platform acceptance follow with authenticated static serving. Synthetic fixture
storage supplies no live NAS evidence. Preserve failed workspaces and original
operation handles; never drain or reuse an older unknown guest.

### Installed product workflow acceptance

After the full source gate, exercise the selected built release on explicitly
owned isolated native and rootless deployments. Use real Caddy/TLS, installed
API/worker/helper roles and Chromium, Firefox and WebKit at both root and
`/management` entrypoints, with fresh browser contexts. Cover authentication and
routing, Library filters and details, README/Files, configuration forms and
representative request/error handling. Source fixtures and mocked HTTP cannot
replace these installed observations.

Keep every required behavior and safety clause. Use unit/component and real
integration tests for deterministic validation, interruption and fault
boundaries, with direct installed workflows for browser and platform behavior.
Run deeper domain/fault combinations at the relevant boundary rather than every
scenario in every browser/profile cell. Supported native schedule/observer
controls and maintenance/Repair require actual positive paths; rootless
restrictions require actual denials. Record real CLI and all fourteen MCP tools
through the shared trusted Caddy at both aliases, including browser/client
overlap, and identify whether report reads refer to genuine worker outcomes.

Identify source, indexed artifacts, installed roles, fixture scope, commands and
observed results in the existing acceptance records. Retain actual hardening,
peer, mount and process/resource-closure observations; no selected command or
security setting may be weakened for a test. Finite stream/deadline/disconnect
and resource-release behavior remains required at the appropriate real boundary;
source review alone does not establish an exercised outcome. No new collector,
evidence schema, binder or instrumented lifecycle framework is required.

Reuse earlier passing evidence only with its original scope and a stated
unchanged-subsystem/source/artifact justification. Repeat checks for changed
behavior, unresolved failures or uncovered requirements. Preserve original
failed results and accepted-operation identities; observe original outcomes and
recovery rather than replaying an effect to manufacture a clean aggregate.
Maintain an explicit missing-clause list: missing required behavior blocks
completion. Source acceptance, disposable installed acceptance and production
rollout remain separate statuses.

### Installed shared-Caddy functional fixture

The optional instrumented runner checks an explicitly provisioned disposable
fixture. Its protected manifest, full profile/prefix/browser matrix, source and
installed artifact bindings, lifecycle proof and finite stream checks are
specified in [web functional testing](web-functional-testing.md). Use its safe
inspection mode before provisioning:

```bash
python -S scripts/check-web-functional.py --help
```

To request the complete instrumented check with the source gate:

```bash
HFCACHE_WEB_FUNCTIONAL_MANIFEST=/absolute/owned/fixture.json \
  scripts/check.sh --require-web --with-build --with-web-functional
```

The flag selects all profiles and strict final mode. Partial reports, failed
attempts and missing prerequisites cannot pass. Direct installed workflow
evidence is recorded separately; it is not a passing invocation of this runner.
Synthetic local storage proves no live NAS or production acceptance.

### Protected host-reader validation

Run the focused protocol/client/policy/peer/daemon/API boundary tests while
changing the fixed helper:

```bash
uv run --locked --extra server --extra mcp pytest \
  tests/unit/test_host_protocol.py tests/unit/test_host_helper_client.py \
  tests/unit/test_host_policy.py tests/unit/test_host_peer.py \
  tests/unit/test_host_daemon.py tests/unit/test_host_models.py \
  tests/unit/test_host_status.py tests/unit/test_host_authorization.py \
  tests/unit/test_host_action_routes.py tests/unit/test_container_host_helper.py
```

These establish local framing/original-pidfd/descriptor ownership, strict models,
bounded inspection and policy/admission/lifecycle behavior. Simulated root
metadata and manager/container outputs are labeled source fixtures. They cannot
establish installed native/rootless identity, SELinux, read-only mount projection,
actual UID/GID maps or Caddy/built-UI behavior. The isolated installed fixture must
use genuine fixed `/opt/hfcache/current` profile bindings and actual managers,
engine and installed bytes. A relocated layout or copied proof is insufficient.
Retain every failed attempt and actual process/cgroup/container drain evidence.
Each owned isolated guest may use its own source label and32-hex identity.
Its root-owned marker still binds the exact fixture UUID, repository,
guest identity and current boot; earlier guest histories are not prerequisites.
Required missing kernel/runtime/browser support is a blocker, never a skip or a
reason to weaken hardening. The full source gate and every required installed
behavior remain necessary; the optional instrumented runner retains its own
strict final acceptance set if requested.

## Offline tests

The default suite is hermetic and removes ambient Hub credentials. Inject a
fake Hub adapter; do not patch client internals or depend on external services.
Cover strict configuration, credential scope, identifiers and duplicates,
paths and sentinel/mount checks, traversal and symlinks, deterministic schemas,
streaming SHA-256 and digest reuse, dependency warnings, atomic references,
retention and publication generations (including gaps and repair preservation),
current protection, over-retention on failure, journal validation/idempotence,
every recovery state, containment, unknown-file preservation, exit aggregation
and redaction. Property tests cover safe paths, retention order, duplicate SHA
observations, journal combinations and preservation of the current revision.

Integration fixtures cover first sync, skips, new publications, accumulation
and rotation at the configured retention limit, upstream 403/404 preservation,
incomplete download, every publication/prune boundary, reference and catalog
reconstruction, dry-run/apply recovery, unknown versions and ambiguous journals,
hardlink and explicit copy publication, public cache deletion, shared-inode
verification, missing/extra/replaced/corrupt files and partial multi-repository
failure. Repair covers both reference switches, grace retention and idempotent
cleanup. HTTP, Unix/TLS, authentication, pagination, receipts, no replay and MCP
use owned fixtures.

## Failure injection

At every point below, the previous current revision must remain usable and no
retained verified revision may be accidentally destroyed. The executable map
in `tests/unit/test_failure_matrix.py` names covering tests and checks they
exist. Its comments distinguish incomplete-transfer fixtures from killing an
actual network transfer.

| Injection point |
| --- |
| before download |
| mid-download |
| after download, before hash completion |
| during manifest creation |
| during staging publication |
| after revision rename, before ref replacement |
| after ref replacement, before pruning |
| during publication-tree removal |
| during hub cache cleanup |
| before and between repair ref replacements |
| during quarterly verification |

## Opt-in and installed acceptance

Live Hub tests use small public model and dataset repositories: resolve a
moving branch, download every file at its SHA, check local-only completeness,
publish/verify, then prove a second unchanged sync avoids download. Select with
`pytest -m live`; external availability never gates the default suite.

NFS tests (`pytest -m nfs`) require an authorized disposable dataset. Prove
hardlinks, atomic rename/reference replacement, racing current readers always
seeing complete trees/manifests during publication and repair, consumer copies
across repair switches and grace expiry, safe retry after expiry,
interruption/restart, no local-root fallback, service-umask readability,
Mapall/shared-group behavior and server denial of consumer create/modify/rename/
delete. Measure download, hash, copy and verification throughput. Network
disruption and reboot tests need a separate operator window.

Installed acceptance checks clean installation and locked Python, unit
verification output, profile-specific target lifecycle, NAS-unavailable boot
with visibly failed archive work, timer persistence, Enforcing SELinux without
unexplained AVCs, DNS/TLS/NFS/hash/Xet under hardening, and rollback. Inspect the
actual verifier's no-IP and credential masks, actual API-container peer access,
TLS/firewall and state-retaining drain. Repository tests cannot supply those
observations. See the [deployment acceptance checklist](deployment-centos-stream-10.md#acceptance-checklist).

Distinguish socket refusal from packet filtering when proving verifier network
isolation. A bounded TCP timeout or missing errno alone proves neither denial
nor a successful connection. Native acceptance binds the actual worker process,
cgroup and network namespace to verified ingress/egress deny programs before
and after fresh attempts, successful same-UID/same-namespace positive controls,
and continuous listener observations with no accepted worker connection.
Rootless acceptance pins the actual applied AF_UNIX-only seccomp policy and its
configured denial errno, proves socket-family availability with the same image
and kernel under the stock policy, and observes successful AF_UNIX creation in
the restricted worker. Unknown outcomes, changed bindings or missing controls
refuse acceptance; do not change isolation to make a probe pass.

## Examples and documentation

Keep human navigation in the [documentation index](README.md). Verify links and
anchors, strict configuration examples, actual REST routes/CLI modes, mounted MCP
tools, role boundaries and script catalog coverage with the offline suite.

Examples are reviewed individually. Shell recipes are syntax-checked; operational
CLI examples are parsed without invoking callbacks. The protected-file REST/MCP
clients run only against synthetic transports. The independent copy helper runs
against owned temporary publication trees, including corrupt and mismatched
evidence. Never execute every example or code fence: installation, image builds,
probes, mounts, service changes and serving workloads have real effects. Safe help
checks use an explicit inventory and must precede runtime/credential access.

Run documentation validation directly with:

```bash
uv run --locked --extra server --extra mcp python scripts/check-docs.py
```

It discovers human Markdown throughout the repository, validates rendered local
links and anchors, checks audience boundaries and requires each helper exactly
once in the catalog with an explicit inspection classification. Generated build,
cache, vendor and ignored session-scratch trees are excluded; architectural
records and newly added human guides are included. It uses the existing locked
Markdown parser, reads repository files only and executes no snippets. The test
suite additionally compares published defaults/ranges to strict models, actual
routes to the REST matrix, mounted tools to their names/argument fields, and role
settings to real launcher arguments. Bad-fixture tests prove failures, including
missing helpers, malformed references and changed numeric defaults/bounds.

Edit human reference tables and their governing source together. Keep independent
route/tool expectations: regenerating a table must not weaken the tests that
check its completeness, authorization or side effects.

The extended build gate also exercises actual installed pre-feature wheels from
retained Git source objects against disposable catalog compatibility fixtures.
It requires the complete repository history for those targets and their locked
base/server/MCP dependency closure in uv's offline cache. Installed package bytes
are compared with the selected old sources before behavior is tested. Synthetic
mount tables and temporary state establish only offline behavior; no archive
initialization command, real mount, service, credential or Hub workload is used.

## Repository map

| Path | Contributor use |
| --- | --- |
| `src/hfcache/` | Domain services, authenticated client, CLI and optional REST/MCP transports |
| `docs/` | Task guides, technical contracts and architectural rationale |
| `web/` | React/TypeScript interface, frozen build inputs and bundled browser assets |
| `packaging/` | Native/container units, configuration, image inputs and runtime templates |
| `scripts/` | Build, install, diagnostic, test and consumer helpers; [catalog](scripts.md) |
| `examples/` | Archive policy, independent copy helper and protected-file MCP client |
| `tests/` | Offline fixtures, explicit opt-in system tests and durable-format goldens |

### Validate SQL Library resources

Run the focused resource and real-listener checks with the locked development
extras:

```bash
uv run --locked --extra server --extra mcp pytest tests/unit/test_library_state.py tests/unit/test_library_api.py
```

These owned fixtures exercise the real fourth-to-fifth SQLite migration, CAS
concurrency, rollback, immutable history, exact publication preservation and
TCP root/prefix administrator workflows. The TCP journey denies artifact opens,
stats/listing and Hub/helper construction while saving, then reconnects from a
fresh HTTP client. It claims no installed Caddy, SELinux/NFS enforcement or
production authority transition. The complete repository gate and integrated
browser/build checks remain separate requirements.

### Validate atomic job admission

```bash
uv run --locked --extra server --extra mcp pytest tests/unit/test_job_schema.py tests/unit/test_job_state.py tests/unit/test_durable_jobs_api.py
```

These owned fixtures use native SQLite COMMIT and real child-process exits before
and after it, fresh-process reopening, one-owner concurrent requests, capacity and
configuration races, immutable/retained evidence and actual TCP root/prefix reads.
Lost-response checks prove one POST and authoritative subsequent observation.
They do not prove worker execution, publication recovery or production cutover.

New job enums use strict JSON input semantics. The audited browser exporter ports
only the four pinned enums and the named job invariants; differential tests use
hand-authored original models. Distinct job_acceptance responses cannot enter the
legacy operation adapter. Run the complete applicable gate after focused checks;
stage acceptance also requires built UI, migration/restore and worker drills.

### Validate claimed workers

```bash
uv run --locked --extra server --extra mcp pytest tests/unit/test_job_attempt_schema.py tests/unit/test_job_protocol.py tests/unit/test_job_ipc.py tests/unit/test_job_process.py tests/unit/test_job_worker.py tests/unit/test_job_worker_bootstrap.py tests/unit/test_job_controller.py tests/unit/test_job_outcome.py tests/unit/test_database_job_process.py
```

Native SQLite constraints and owned controller/worker processes exercise fixed
roles, exact capabilities/epochs, immutable report replay, persisted SHA pins,
controller restart and global serialization. The actual HTTP root/prefix fixture
publishes ordinary files and verifies them offline. Lost acknowledgements must
observe the same committed scope; neither a new domain run nor a second writer
is a recovery mechanism. Process termination after publication preserves an
uncertain hold until artifact reconciliation.

[Archive effect ownership](archive-ownership.md#sql-claims-drain-and-fallback)
describes the boundary between an attempt, its producer and its command owner.
The [worker progress tests](../tests/unit/test_job_worker_progress.py) exercise
sealing a live callback and refusing stale callbacks. The [Sync tests](../tests/unit/test_synchronize.py)
exercise the exact journal and staging scope, and deny publication and cache
deletion from SDK threads with fresh contexts. The
[job recovery tests](../tests/unit/test_job_recovery.py) observe the actual
producer and both original flocks during cancellation, then verify the joined
drain and retained staging evidence.

These fixtures own their SQLite files, sockets, child processes and archive trees.
They do not access production data or establish installed mount/SELinux/cgroup
isolation, deployment cutover, fenced restore or schedule activation. Run the
applicable full gate after focused checks and retain failed attempts as evidence.

### Validate durable-state failures

Choose a fresh owned temporary directory for every attempt and retain it with the
command, source identity and result. Do not reuse a previous `--basetemp` path or
rely on shared pytest temporary-directory retention to preserve failed processes'
SQLite files, publication trees and logs. Keep the owned path short enough for
the fixture's Unix socket addresses (at most 107 UTF-8 bytes); use a fresh short
basename, without a symlink or permission change.

```bash
uv run --locked --extra server --extra mcp pytest -q \
  tests/unit/test_database_job_process.py \
  tests/unit/test_job_native_faults.py \
  tests/unit/test_writer_authorization.py \
  tests/unit/test_checkpoint_role.py \
  tests/unit/test_reader_lifecycle.py \
  tests/unit/test_authority_compatibility_process.py \
  --basetemp .scratch/dsf-1
```

These checks cross actual controller COMMIT and filesystem publication boundaries,
then inspect durable messages, immutable intent, original outcomes and exact
publication evidence after restart. Real SQLite full, busy, bounded-queue and WAL
pressure must leave no partial admission or report acknowledgement. Configured
longer report-retry windows can prove same-worker reconnect; separate production
default-budget cases must also prove truthful bounded worker exit and retained
uncertainty or the exact already committed outcome. A test retry window does not
change production defaults or authorize replacement from a timeout.

[Writer authorization tests](../tests/unit/test_writer_authorization.py) exercise
allowed statement reuse, submitted owner-command denial after real checkpoints,
uncached runtime qualification, rollback without implicit commit and fatal loss of
control isolation. Callback failures must close the owner without a later request.
A lost observation after native COMMIT must withhold acknowledgement, preserve the
committed row and stop queued DML. Keep actual-COMMIT pause/process-death fixtures
attached to the native control path when changing preparation
([decision 170](adr/decision-170.md)).

[Checkpoint-role tests](../tests/unit/test_checkpoint_role.py) enforce the
[fixed maintenance role](adr/decision-170.md#checkpoint-role-amendment-2026-11-13).
They must exercise actual threshold PASSIVE/TRUNCATE calls, main preparation reuse,
submitted checkpoint denial, pinned-reader refusal/recovery and custom limits.
Retain the existing PASSIVE frame comparison and unexamined TRUNCATE result row.
Cut actual maintenance setup/authorization/native close boundaries, including a
wrapper raising after native close, and prove retained ownership/closed admission.
Maintenance close retry after writer exit must not become caller-thread main
close retry. A failed-constructor case must discard exception/caller references,
run garbage collection and still prove strong native/owner retention and exclusion
of a second owner, including persistent maintenance-close failure before any
owner is returned. Prove the fatal quarantine retains at most one entry per
unresolved owner/its fixed two writable handles, never evicts unresolved entries
to fit a global cap and never releases unknown main authority. Keep original application
COMMIT faults attached to native COMMIT.

[Reader lifecycle tests](../tests/unit/test_reader_lifecycle.py) exercise fresh
health with retained preparation, exact cohort installation for general SQL,
strict owner-command denial, partial/reentrant failure, original aggregate limits
and lease deadlines, cross-thread expiry and failed-close metadata retention.
Keep the [backup/resilience checks](../tests/unit/test_read_resilience.py) and
actual health/currentness/privacy checks. Early benchmark evidence must trace the
fixed health SELECT and its plan once alongside general queries; diagnostic cache
reuse alone cannot establish latency acceptance.

The compatibility fixture runs actual wheel clients and observers against the
selected API, then stops that API and exercises the genuine closed downgrade
barrier. Preserve known originals, unknown handles, disabled imported schedules
and unchanged database/archive/host state. A refused connection to the stopped
API is different evidence from selected HTTP refusal. Source installer/startup
guards do not qualify an installed principal, manager, mount or security policy.

Use the [indexed write-pressure workload](read-index-performance.md#measure-reads-during-job-and-configuration-writes)
to measure reads during native progress and configuration commits. Run hardware
measurements separately from other heavy owned tests under the declared resource
budget; keep failed distributions and writer evidence. The full applicable gate
and actual production-built storage-denied UI/API/CLI/MCP journeys remain required.

### Validate durable progress and reconnects

```bash
uv run --locked --extra server --extra mcp pytest tests/unit/test_retained_job_event_parser.py tests/unit/test_job_observation_models.py tests/unit/test_job_progress_schema.py tests/unit/test_job_observation.py tests/unit/test_job_progress_execution.py tests/unit/test_job_worker_progress.py tests/unit/test_hub_progress.py tests/unit/test_job_streams.py tests/unit/test_durable_job_observation_api.py tests/unit/test_job_observation_client.py tests/unit/test_cli_jobs.py tests/unit/test_cli_job_observation.py tests/unit/test_job_observation_functional.py tests/unit/test_job_observation_helper.py
```

These fixtures check exact decimal precision/overflow, unknown totals, bounded
coalescing, native monotonic constraints, immutable ACK replay, retained event
prefixes and original successful/failed results. Real owned workers pause after
a measured transfer before completion. Partial failure preserves measured work;
it cannot invent a completed verification scope. Concurrent SQL readers and
finite HTTP event streams release their metadata leases before network waits.
Authentication, disconnect, slow-reader deadlines, late privacy changes and
polling fallback have explicit failure tests.

When changing retained-event decoding, compare strict JSON acceptance for all
event kinds, including enum/date values, duplicate keys and unknown future fields.
The parser fixtures compare the private validation path with the public event
contract. Real SQLite fixtures verify malformed history is preserved and refuses
both pruning and acknowledgement of the next progress append. Parser timings
alone do not prove read responsiveness during native progress commits.

The required web gate also runs `scripts/check-web-job-observation-fixture.py`
through owned Caddy with private trusted TLS, API Basic auth and real SQLite.
It builds a test-only entry importing the production durable observer, starts a
fresh browser with unavailable local storage, follows the same job from a fresh
CLI, interrupts observation and exercises gap resnapshot and polling fallback.
Admission remains one POST. Its prerequisites are the same pinned browser,
Caddy and NSS tools as the [indexed fixture](#indexed-browsing-fixture).
It qualifies source behavior in its owned fixture, not installed confinement or
deployment authority. Existing production-UI workflows, legacy recovery and
separately authorized cutover requirements remain applicable.

### Validate recovery and desired schedules

```bash
uv run --locked --extra server --extra mcp pytest tests/unit/test_job_recovery_models.py tests/unit/test_job_recovery_schema.py tests/unit/test_job_recovery.py tests/unit/test_job_actions.py tests/unit/test_job_schedule_models.py tests/unit/test_job_schedule_calendar.py tests/unit/test_job_schedule_state.py tests/unit/test_job_schedule_schema.py tests/unit/test_job_schedule_admission.py tests/unit/test_job_schedule_runner.py tests/unit/test_job_schedule_process.py tests/unit/test_job_schedule_execution.py tests/unit/test_durable_job_actions_api.py tests/unit/test_job_schedule_api.py
```

These owned fixtures use actual SQLite transactions, process loss, exact stopped
identity and protected fixture fencing. Crash windows distinguish complete original
report/journal bookkeeping from publication-only or unknown evidence. Retry keeps
the admitted full configuration and sealed unfinished selection; explicit child
retry keeps historical failed-entry versions/pins. Cancellation races with claim,
joined retry and publication, with no invented original result. A prior reference
whose initial identity was not captured can require Needs attention rather than
an unjustified no-publication cancellation. Existing grace/cleanup rules remain.

Schedule fixtures cover gap/fold timezones (including half-hour changes), skipped/
latest misfires, wall-clock rollback, desired-state pause/edit, due admission races,
full global byte accounting, SIGKILL before commit and after commit before ACK,
and independently admitted manual intent after coalescing. Imports stay disabled
and the protected gate defaults closed. Passing these source checks does not
qualify installed fencing or authorize a production timer transition.

The independent wire oracle uses original JSON-mode serializers, bounded malformed
examples and hand-authored source inputs rather than synthesizing samples from
the exported IR. Aggregate/attempt original scope, imported-source SHA256 and
calendar grammar have matching pure browser ports. Native format changes need an
actual retained predecessor-binary refusal/read drill, with unchanged logical
state proved before and after. Preserve failed attempts and exact source/artifact
identities along with the final full strict web/build gate.

The required web gate also runs `scripts/check-web-job-recovery-fixture.py`,
building a test entry that imports the production typed client and observer.
Its real Caddy/TLS/Basic/SQLite/worker journey covers historical failed-item retry,
queued and cooperative cancellation, separate partial originals, fresh CLI
discovery, controller restart and disabled imported calendars at both prefixes.
It uses the same preprovisioned tools as the indexed fixture. Acceptance requires
all workers, API/control/database owners and the exact browser process to join;
fallback killing or an incomplete close report fails the fixture. Retained failed
journeys remain diagnostic evidence, without establishing installed or live
authority. No production schedule activation follows from this source check.

### Validate authority cutover and recovery

```bash
uv run --locked --extra server --extra mcp pytest tests/unit/test_authority_models.py tests/unit/test_authority_schema.py tests/unit/test_authority_sources.py tests/unit/test_authority_import.py tests/unit/test_database_authority_fencing.py tests/unit/test_database_backup.py tests/unit/test_database_restore_schema.py tests/unit/test_database_restore.py tests/unit/test_database_restore_boundaries.py tests/unit/test_database_policy.py tests/unit/test_authority_selection.py tests/unit/test_database_admin.py tests/unit/test_authority_runtime.py tests/unit/test_authority_compatibility_api.py tests/unit/test_authority_runtime_functional.py
scripts/check.sh --require-web --with-build
```

The owned cutover fixture runs the actual private parser through root/service/root
phases, exact original stores, native SQLite import and backup, external publication
and interrupted-marker repair. Process tests hold original kernel locks and join
the actual prior owner; no saved `drained` flag qualifies a transition. Restore
tests preserve local device/inode lineage, simulate interruption before and after
replacement, rotate execution identity, retain claim high-water and distinguish
queued/no-attempt release from missing/newer authoritative graphs and uncertain
publication outcomes. Downgrade retains a closed barrier and complete export.

The selected runtime fixture uses real trusted TLS at root and management prefixes,
SQL Save, one Sync, persisted positive transfer measurements, typed worker IPC,
fresh CLI original-result lookup, a separate offline verifier, fourteen read-only
MCP tools and a new server process following the same job without another POST.
Its explicit local collector uses the production `require_nfs=False` source seam;
this establishes no installed NFS health or confinement. Private artifact goldens
test strict grammar only, never fencing authority.

For a private durable-format change, retain an actual predecessor wheel/script
parser and compare logical state and identities before refusal and current reopen.
A refusal probe against a newly created current database is distinct from a real
forward migration; test both when relevant. Preserve partial artifacts, failed
attempts and exact source/checksum/artifact identities. Never use production stores
for these drills. See the [operator runbook](database-authority.md) for protected
credentials, eight-role root versus six-role service qualification, installed
custody prerequisites and the separately authorized transition. These source checks
do not provision cgroups, credentials, SELinux policy, locks, mounts or timers.

## Validate database Library and Jobs

The strict web/build gate includes the normal production UI against an owned
selected SQLite authority, real worker processes and loopback Caddy/TLS/Basic.
Provision the existing pinned web tools, Chromium, Caddy and NSS certutil first.
Supply their actual absolute paths when running the standalone source fixture:

```bash
uv run --locked --extra server --extra mcp python scripts/check-web-database-fixture.py \
  --caddy /absolute/tool/caddy --certutil /absolute/tool/certutil \
  --browser-cache "$PWD/web/.cache/ms-playwright"
```

This builds the normal application entry and verifies Save, raw conflict retention,
version-guarded Save and sync, lost-response GET reconciliation, storage-disabled
fresh-session job discovery, cancellation and frozen failed-item retry. It checks
keyboard use, mobile layout, actual200% zoom and accessibility. Separate API
process reopen and real paused backup/restore phases exercise the same public job
identity and held admission at both empty and `/management` prefixes. REST, CLI
and fourteen read-only MCP tools retain their existing boundaries.

The same build exercises target-qualified Library and repository reads at
`/management`. The fixture creates two owned publication trees and supplies
the managed mount identity locally. The browser filters desired and observed
placements, opens exact files on each target and reads the managed target's
last-known inventory during an outage. Pass `--qualified-reads` to run that
journey on its own. The full run continues through qualified Retry and Cancel,
including lost acknowledgments and original-key lookup. Use `--qualified-actions`
to run the two-target journey with those job actions and their worker drain.

All fixtures use generated credentials and synthetic source-owned archives/state.
A path, browser, API, SQL, worker or closure failure refuses acceptance and retains
its evidence; a forced cleanup cannot satisfy normal drain. Use a short local
`--runtime-parent` for Unix sockets and a new owned `--workspace` to retain results.
Do not aim this helper at an installed database or existing archive. Source tests
do not qualify production credentials, filesystem/SELinux confinement, host
cohort fencing or a live schedule transition. Those rollout prerequisites remain
in the database operator runbook and require separate authorization.

The complete required gate remains `scripts/check.sh --require-web --with-build`.
