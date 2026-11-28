# REST API reference

The writer exposes authenticated metadata reads, synchronous validation and keyed
jobs under `/api/v1`. The operational [CLI](cli.md) and [Python client](api-client.md)
use this interface. The writer owns archive policy, Hub authority, preflight,
local locking, publication and recovery. The private offline worker owns actual
verification. HTTP never invokes CLI callbacks or starts a worker automatically.
The optional [MCP interface](mcp.md) has a distinct read-only credential and protocol.

## Connect and authenticate

Use verified HTTPS off-host, with the configured public prefix before `/api/v1`,
for example `https://archive.example.com/management/api/v1/version`. Native Unix
clients can use unprefixed `/api/v1` on the same application; only corroborated
Unix transport scope selects that authority. Headers cannot manufacture locality.
Native Unix also accepts the configured prefix; links follow the effective spelling.

Every surface authenticates before routing and body validation: health, errors,
unknown paths, unsupported methods, schema and optional interactive docs. REST
writer credentials grant read/write; REST readers grant read. An MCP-reader bearer
has no REST authority, and a Hub token is never an API credential. All readers must
be entitled to the whole archive, including restricted metadata; there are no
per-repository ACLs. An operation ID is not authentication.

Use a separately provisioned protected token **pathname**, never a literal bearer
in command arguments or URLs. The client reads that selected source and sends
`Authorization: Bearer <selected value>` internally. There is no token issuance,
OAuth login, ambient discovery, redirect or proxy fallback. See
[client setup](api-client.md#client-configuration-and-setup) and
[server credentials](server.md) for file/name delivery and restart-based rotation.

An optional application-owned [Basic administrator](server.md#basic-administrator)
provides the same public `rest-writer` class and `read`/`write` capability array.
It does not issue a bearer, authenticate MCP or extend existing strict wire
schemas. Its stable subject and separate administrative grants are internal;
host/configuration administration and authenticated SPA serving require their
separate implemented boundaries. Browser JavaScript never handles a password.

Missing REST credentials advertise Basic and Bearer when Basic is configured.
Explicit REST Basic failures when the provider is configured advertise only
`Basic realm="hfcache", charset="UTF-8"`; explicit bearer and all MCP failures
retain `Bearer realm="hfcache"`; disabled Basic preserves that legacy challenge.
There is no provider fallback. One original
Authorization field is allowed, at most 8192 encoded bytes; Basic's decoded UTF-8
username/password ceilings are 128/1024 bytes. Configured Basic's header/query/
content-length work bounds and transport proof may refuse before expensive
verification; ordinary route, Host/Origin and body errors follow authentication.
Missing credentials and bearer authentication retain their existing precedence
over request-size/work errors.

Every Basic method except GET/HEAD, including OPTIONS, TRACE, CONNECT and unknown
paths, requires exactly one Origin equal to configured `basic.origin`, JSON media
type and exactly `X-Hfcache-Request: 1`. Missing/null/foreign/duplicate Origin,
form/text/multipart bodies, content encoding and missing/duplicate/wrong intent
headers refuse with HFAPI010/403 before receiving a body. Credentialed browser
preflights cannot supply this actual request contract. Bearer clients retain
their no-Origin behavior. Basic's separate two-active/eight-waiting verifier and
global 30-failure/reservation sliding 60-second budget return HFAPI021/429/exit20 on capacity
or throttling; no domain admission follows that refusal. Basic is authenticated
on native corroborated Unix or numeric-loopback HTTP; remote access requires TLS
or the configured trusted-proxy proof. These source behaviors establish no
production deployment or shared-Caddy UI availability.

## Routes and effects

The legacy and indexed routes below retain their original-target scope. The
separately enabled [storage resource profile](#storage-resource-profile) exposes
versioned target registration and desired placement through `/api/v3`; those
resources do not grant provider or target-aware execution capability.

Paths in this canonical matrix are relative to `/api/v1`. R permits a REST reader
or writer; W requires a writer. Synchronous calls return metadata/validation;
keyed jobs require `Idempotency-Key` and return durable admission before execution.
A receipt is a control-state write even when archived content is unchanged.
Ordinary logs/process activity are outside the archive-effects column.

`archive` is the shared local exclusive flock through domain persistence;
`worker archive` is that lock held by the offline verifier. Preview does not grant
apply authority. All POSTs reject query parameters. Optional docs require
`interactive_docs=true`; the authenticated schema remains available when docs are off.

| Method/path | Mode | CLI mapping | Capability | Execution | Archive lock | Hub contact | Archive effects | Control-state effects |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `GET /version` | default | version --server | R | synchronous | none | no | none | none |
| `GET /capabilities` | default | SDK / HTTP | R | synchronous | none | no | none | none |
| `GET /host/status` | default | browser / HTTP | internal host-read | synchronous protected helper read | none | no | none | none |
| `GET /host/sync-observer` | default | browser / HTTP | internal host-read | synchronous protected helper read | none | no | none | none |
| `POST /host/sync-schedule/validations` | default | browser / HTTP | internal schedule-write | synchronous protected helper validation | none | no | none | none |
| `POST /host/sync-schedule/changes` | default | browser / HTTP | internal schedule-write | keyed fixed host action | none | no | none | receipt/events/result + private host outcome state |
| `GET /host/sync-schedule/changes/{operation_id}` | default | browser / HTTP | internal host-read + original key | synchronous protected outcome read | none | no | none | none |
| `POST /host/sync-observer/stops` | default | browser / HTTP | internal observer-stop | keyed fixed host action | none | no | none | receipt/events/result + private host outcome state |
| `GET /host/sync-observer/stops/{operation_id}` | default | browser / HTTP | internal host-read + original key | synchronous protected outcome read | none | no | none | none |
| `GET /host/journal` | default | browser / HTTP | internal host-read | synchronous protected helper read | none | no | none | none |
| `GET /config` | default | browser / HTTP | internal config-read | synchronous protected helper read | none | no | none | none |
| `POST /config/validate` | installed | config validate (installed) | R | synchronous | none | no | none | none |
| `POST /config/validate` | candidate | --config PATH config validate | W | synchronous | none | no | none | none |
| `POST /config/validate` | managed | browser / HTTP | internal config-write | synchronous | none | no | none | none |
| `POST /config/applications` | managed | browser / HTTP | internal config-write | keyed guarded helper application | none | no | none | receipt/events/result + private configuration outcome state |
| `GET /config/applications/{operation_id}` | default | browser / HTTP | internal config-read + original key | synchronous protected outcome read | none | no | none | none |
| `GET /archive/inspection` | default | archive init --inspect | R | synchronous | none | no | none | none |
| `POST /archive/initializations` | default | archive init --confirm | W + initialization gate | keyed job | archive | no | initial layout/sentinel | receipt, events and result |
| `POST /diagnostics` | read_only=true | doctor --read-only | R | keyed job | none | yes | none | receipt, events and result |
| `POST /diagnostics` | read_only=false | doctor (probes) | W | keyed job | archive | yes | temporary health probes | receipt, events and result |
| `POST /plans` | installed | plan (installed) | R | keyed job | none | yes | none | receipt, events and result |
| `POST /plans` | candidate | --config PATH plan | W | keyed job | none | yes | none | receipt, events and result |
| `POST /plans` | managed | browser / HTTP | internal config-write + derived Hub permission | keyed job | none | derived scope | none | receipt, events and result |
| `POST /syncs` | default | sync | W | keyed job | archive | yes | journals/cache/publication/catalog/report | receipt, events and result |
| `GET /catalog/search` | default | search | R | synchronous | none | no | none | none |
| `GET /catalog/facets` | default | tags | R | synchronous | none | no | none | none |
| `GET /catalog/repositories/{repository_type}/{namespace}/{name}` | default | catalog show TYPE:ID | R | synchronous | none | no | none | none |
| `GET /catalog/repositories/{repository_type}/{namespace}/{name}/variants` | default | catalog variants TYPE:ID | R | synchronous | none | no | none | none |
| `POST /catalog/refreshes` | default | catalog refresh [selectors] | W | keyed job | archive | no | supplemental metadata | receipt, events and result |
| `GET /status` | default | status [selectors] | R | synchronous | none | no | none | none |
| `GET /repositories` | default | list [selectors] [--type] | R | synchronous | none | no | none | none |
| `GET /repositories/revisions` | default | list --revisions [selectors] [--type] | R | synchronous | none | no | none | none |
| `GET /verification/estimate` | default | verify --estimate | R | synchronous | none | no | none | none |
| `POST /verifications` | mode=new | verify --new [--run-id] | W | keyed job | worker archive | no | report/catalog | receipt, events and result |
| `POST /verifications` | mode=full | verify --full | W | keyed job | worker archive | no | report/catalog | receipt, events and result |
| `POST /verifications` | mode=revision | verify --revision | W | keyed job | worker archive | no | report/catalog | receipt, events and result |
| `POST /prune-plans` | default | prune --dry-run | R | keyed job | none | no | none | receipt, events and result |
| `POST /prunes` | default | prune --apply | W | keyed job | archive | no | guarded domain mutation/audit | receipt, events and result |
| `POST /purge-plans` | default | purge --dry-run [selectors XOR --all-unmanaged] | R | keyed job | none | no | none | receipt, events and result |
| `POST /purges` | default | purge --apply [selectors XOR --all-unmanaged] | W | keyed job | archive | no | guarded domain mutation/audit | receipt, events and result |
| `POST /recovery-plans` | default | recover --dry-run | R | keyed job | none | no | none | receipt, events and result |
| `POST /recoveries` | default | recover --apply | W | keyed job | archive | no | guarded domain mutation/audit | receipt, events and result |
| `POST /quarantine-plans` | default | quarantine --dry-run IDs | R | keyed job | none | no | none | receipt, events and result |
| `POST /quarantine-cleanups` | default | quarantine --apply IDs | W | keyed job | archive | no | guarded domain mutation/audit | receipt, events and result |
| `POST /repairs` | default | repair TYPE:ID@SHA [--reason] | W | keyed job | archive | yes | guarded domain mutation/audit | receipt, events and result |
| `GET /runs` | default | runs list | R | synchronous | none | no | none | none |
| `GET /runs/{run_id}` | default | runs show RUN_ID | R | synchronous | none | no | none | none |
| `GET /repositories/{repository_type}/{namespace}/{name}/references/{revision}` | default | SDK / HTTP | R | synchronous | none | no | none | none |
| `GET /repositories/{repository_type}/{namespace}/{name}/manifests/{commit_sha}/{publication_id}` | default | SDK / HTTP | R | synchronous | none | no | none | none |
| `GET /repositories/{repository_type}/{namespace}/{name}/publications/{commit_sha}/{publication_id}/card` | default | browser / HTTP | R | synchronous | none | no | none | none |
| `GET /operations` | default | SDK / HTTP | R | synchronous | none | no | none | none |
| `GET /operations/lookup` | default | operations lookup | R | synchronous | none | no | none | none |
| `GET /operations/{operation_id}` | default | operations show | R | synchronous | none | no | none | none |
| `GET /operations/{operation_id}/result` | default | operations wait | R | synchronous | none | no | none | none |
| `GET /operations/{operation_id}/events` | default | operations wait | R | synchronous | none | no | none | none |
| `GET /jobs/readiness` | default | browser / HTTP | R | bounded helper/worker observation | none | no | none | none |
| `GET /operations/intent` | default | browser / HTTP | R + original key | bounded original namespace read | none | no | none | none |
| `POST /operations/intent/retire` | default | browser / HTTP | Basic + original key | exclusive executor/effect review | archive | no | none | permanent original-intent disposition |
| `GET /health` | default | SDK / HTTP | R | synchronous | none | no | none | none |
| `GET /openapi.json` | default | SDK / HTTP | R | synchronous | none | no | none | none |
| `GET /docs` | optional | SDK / HTTP | R | synchronous | none | no | none | none |

Basic keyed jobs additionally require fresh protected host permissions at
admission and immediately before dispatch. Archive jobs require `archive`, Hub
sizing/diagnostics require `hub`, and maintenance previews require `control`;
non-read-only diagnostics require both `hub` and `archive`. Archive initialization
is denied for Basic. Unknown actions deny. Generic Job adapters observe exact admitted duplicates
before fresh effect authorization; new admissions still repeat these checks.
Managed configuration and fixed host-effect POSTs retain independent fresh
authorization and original-key GET/outcome confirmation rules.
Original operation lookup/result reads remain available without them. Service
bearers retain their existing behavior. See the exact
[action matrix](host-administration.md#fresh-basic-admission-and-uncertainty).

## Protected host status

`GET /api/v1/host/status` accepts no query parameters and requires the internal
`host-read` capability. Ordinary reader/writer and MCP bearers have no such grant.
Successful authentication returns the ordinary read wrapper with command
`host status`, `config_fingerprint: null`, and the strict `HostStatus` data object.
Its configured archive UUID must match the outer response. The read neither
scans archive contents nor acquires metadata/operation/configuration/archive
locks. It creates no receipt and contacts no Hub service.

The projection distinguishes `supported`, `guarded`, `unknown`, `unavailable`,
six explicit effective permissions/reasons, selected release/policy/source
binding and fixed system unit/timer/sync-schedule facts. Missing, unsafe, busy or
timed-out helper proof returns typed unavailable data with every permission
false. It never fabricates inactive services or archive health. For keyed Basic
admission the same unavailable proof is `HFAPI022`/HTTP503/exit20; a known denial
is `HFAPI002`/HTTP403/exit10. Accepted operations retain original handles and are
not replayed after a failed observation. See
[status schema](schemas.md#185-host-status-schema-1) and the
[protected helper contract](host-administration.md).

## Metadata reads

Repository path components are separately validated: type is `model` or `dataset`,
then namespace/name. References select `current` or a full lowercase 40-character
SHA; manifests require both SHA and exact 32-lowercase-hex publication ID. Run and
transaction identifiers retain their domain grammars. No parameter is an arbitrary
filesystem path, and no endpoint serves repository payload files.

Status covers configured repositories plus unmanaged published data. Unknown
selectors fail HFARG004. Inventory reads authoritative references/manifests, even
when a derived catalog is missing or corrupt; missing confidence remains unknown
and never authorizes rebuilding a catalog. Metadata checks validate safe paths,
configured archive identity, repository/SHA/publication/generation and canonical
locators. They do not claim sentinel revalidation on every read. Exact report
reads check archive UUID, filename/time and run identity; informational latest-run
summaries can ignore unreadable or mismatched reports. Verification catalogs are
derived and have no archive-ID field; exact publication keys govern confidence.

`health.ready` describes daemon readiness, not archive integrity, mount proof,
initialization or an open execution lane. `policy_valid` is true/false after a
fresh diagnosis, or null if capacity prevents it; archive diagnostics can be null.
Health neither probes writability nor repairs/rebuilds state. Version/capabilities
remain available if the installed archive policy later becomes invalid; startup
still requires valid server configuration, credentials and initial policy.

### Catalog reads

Catalog routes use the same authenticated, bounded metadata pool and strict
`ReadResponse`. Their Envelope data is an independently strict schema-1
[catalog payload](schemas.md#172-catalog-payloads). Search accepts `type`, `q`,
repeated `tag_all`/`tag_any`, `tag_source`, `scope`, `revision_scope`, `format`,
`quantization`, `quantization_method`, `bits`, `max_variant_bytes`, `limit`,
`cursor`. Facets accepts the same query plus required `facet` (`tag`, `format`,
`quantization_method`, `quantization`). Scalars cannot repeat. Numbers use
canonical unsigned decimal spelling; booleans, signs and fractions refuse.
Unknown keys and GET bodies refuse. Tags normalize as in configuration.

Detail and variant collections accept `revision_scope` and paired `commit_sha`/
`publication_id`; the model-only variants collection additionally accepts `limit`/`cursor`. An exact pair
selects that retained publication, including a noncurrent one; a vanished pair
returns 404 without falling back. Detail has at most 64 observation summaries;
full variants are separately paged. Reads never scan payloads, acquire the archive
lock, refresh metadata, resolve Hub credentials or write. Availability describes
retained declarations, not a fresh integrity check. Entire scoped coverage and
`HFWRN011` qualify known matches, including zero. See [predicate and provenance
semantics](discovery.md#queries-coverage-and-pages).

The [browser detail page](web-ui/repository-details.md) resolves current separately
and then supplies the selected exact pair to publication panels. The recognized
shell path is `/ui/repositories/{model|dataset}/{namespace}/{name}`, with the
configured public prefix. Its browser fragment admits only paired lowercase
`commit_sha` (40hex)/`publication_id` (32hex) and
`tab=overview|details|files|revisions|integrity|activity`; both identity fields or
neither are required. The fragment is bounded to8192UTF-8 bytes and rejects
duplicates/unknown fields. Shell queries, malformed identity paths and arbitrary
SPA fallback remain refused. No REST endpoint or permission is added.

The browser also validates that the full-SHA retained reference still names the
selected publication/generation. The existing manifest endpoint can read a
preserved repair predecessor; manifest existence alone cannot establish current
retained membership. This browser join does not narrow that established REST
behavior or make optional catalog/card availability the membership authority.

REST manifests remain complete bounded artifacts; they do not acquire file-table
`limit`/`cursor` parameters. The browser pages accepted file metadata locally and
refuses an oversized artifact explicitly. A manifest-file digest is available
from the existing exact card read, including `not_captured`; it must not be
invented by hashing reserialized HTTP JSON. Missing supplemental detail does not
erase independently validated authoritative inventory or manifest evidence.

The API version and exact capabilities object remain unchanged: existing `reads`
covers these additive reads. New catalog schemas are independently versioned and
advertised in OpenAPI; adding a capability field would break strict existing
clients. Catalog cursors bind route, normalized predicates, visible policy and
curation, exact refs, observations, ordering and coverage. Tag-only edits can
invalidate them even when the old operational fingerprint remains unchanged.

### Read response

A strict schema-1 `ReadResponse` contains exactly:

| Field | Meaning |
| --- | --- |
| `schema_version` | Integer 1 |
| `request_id` | Server-generated HTTP request identity |
| `archive_id` | Snapshot or startup-pinned configured UUID; not sentinel proof |
| `config_fingerprint` | Fresh policy fingerprint, or null for policy-independent diagnostics |
| `envelope` | Complete schema-1 domain Envelope, or one explicitly paged data projection |
| `next_cursor` | Opaque continuation, or null |

Request IDs never replace a report's domain run ID. Failed inspection/validation
can return HTTP 200 with a failed Envelope. Preserve its warnings, errors, partial
data and exit classification. [CLI output](cli.md#4-json-output) defines the Envelope.

References return `locator_base="published/"`. Manifests return
`tree_base="archive-root/"`. Pin SHA, publication ID, generation and locator;
never substitute a newer current publication when an exact instance disappears.
Use the [consumer data path](consumers.md) for bulk copying and local verification.

### Pagination and budgets

Status/inventory/revision pages accept repeated `selector`, optional `type`,
`limit` and `cursor`. Report/operation inventories accept their documented bounded
pagination; operation events use integer `after` and `limit`. Other metadata reads
reject query parameters. Unknown keys, repeated scalars, coercive numeric forms,
nonempty GET bodies and malformed domain values refuse, including chunked input.
Limits are positive ASCII decimal integers, default min(100, configured maximum).
REST selectors are at most 100 values of 256 characters; cursors at most 256.
Raw query bytes are capped at 8192; total header name/value bytes at 32768.

Status preserves configuration order followed by unmanaged publication order.
Inventory uses canonical repository order; revisions then use retained publication
generation. Report IDs use reverse timestamped filename order. Cursors bind route,
normalized filters, policy fingerprint and a digest of the complete selected array.
Changed scope/policy/array or an out-of-range offset returns 409; malformed encoding
returns 422. Restart the walk after a stale cursor. Pages are not an archive-wide
snapshot; ancillary fields may change independently. Walk until `next_cursor=null`.

Normal responses default to 8 MiB. Metadata scans default to 10,000 entries and
64 MiB per artifact **and aggregate** source bytes. Small pages do not bypass those
underlying scans. Exhaustion is HFAPI005/503, never an empty/truncated success or
an upgrade of unknown verification confidence. Reports/manifests/results have a
distinct encoded stream bound of `max_artifact_bytes * 8`, pre-counted before
headers, with chunks at most 8192 bytes. Parsed representation remains bounded;
this is neither an unbounded file relay nor payload transfer. The metadata lease
lasts through worker and response/stream completion, including disconnect.

Public operational CLI collection is bounded too: per-response bytes, cumulative
identity-digest bytes, page count and aggregate serialized rows. `list --revisions`
checks membership, counts, archive/fingerprint, current/exact publication identity,
uniqueness and generation order while retaining empty/unmanaged base rows. Any
inconsistency or exhausted limit fails explicitly; no silent partial inventory is
success. Direct internal query APIs are not an alternate unbounded operational CLI.

## Command requests

Bodies require exactly one `Content-Type: application/json`, optionally with a
quoted or unquoted UTF-8 charset, and no `Content-Encoding`. The server rejects
duplicate keys, nonfinite numbers, invalid Unicode and nesting deeper than 32.
The request limit applies to actual received bytes, including chunked bodies.
Objects forbid unknown fields and coercion. Route URLs
choose preview/apply; a posted plan, preview operation ID, mode override or client
filesystem proof never authorizes apply. Common selectors default to `[]`, are
validated, deduplicated and sorted for canonical admission. There are at most 100
selectors, each at most 256 characters.

- Sync/installed plan take `selectors`. Candidate plan additionally takes nonempty
  `candidate` TOML text. Planning uses Hub metadata without payload downloads or
  archive mutation; failures retain useful results for other repositories.
- Diagnostics require explicit literal `read_only=true` for reader authority;
  ordinary probing requires writer authority. Both contact the Hub. Read-only
  skips archive-write probes and lock; probing uses temporary health artifacts.
- Validation takes `{}` for installed policy or `{"candidate": "..."}` for a
  writer-authorized candidate. It is synchronous and creates no receipt.
- Verification takes `mode` exactly `new`, `full` or `revision`. `revision` is
  non-null exactly for revision mode; `run_id` may be non-null only for new mode.
  Explicit null is accepted for unused scope fields. Actual verification
  is offline, locked and persists reports/catalog; estimates neither hash nor submit.
- Prune uses configured selection; a SHA suffix does not override retention policy.
  Purge requires whole-repository selectors XOR `all_unmanaged=true`; empty scope,
  revision selectors and currently configured repositories refuse.
- Recovery takes exactly `{}`. Quarantine requires 1–100 explicit transaction IDs,
  sorted/deduplicated, with complete batch proof before any removal.
- Repair requires exact `TYPE:ID@SHA`; `reason` defaults to `operator_requested`,
  maximum 2048 characters. It accepts no Hub endpoint, credential or source override.
  Installed secrets are redacted from the audit reason before persistence.
- Initialization requires `archive_root`, canonical UUID `archive_id` and literal
  `confirm=true`. Root paths are absolute, at most 4096 UTF-8 bytes, with no dot,
  traversal, backslash or nonprintable components. The root/UUID must match
  installed authority; they never choose a different archive.

### Offline catalog refresh

`POST /catalog/refreshes` accepts only `selectors=[]`, `revision_scope=retained`,
`tags=true`, `technical=true`. Selectors are at most 256 raw canonical whole
repository identities; they sort/deduplicate, and revision suffixes, paths and
URLs refuse. Flags are strict booleans with at least one enabled. This writer-only
keyed operation uses the existing FIFO lane, original shared archive guard and
exact receipt/event/result observation. Admission grants no configuration-install,
credential override, verifier dispatch or model download authority.

Fresh installed curation and scope are resolved after lock wait, retaining admitted
operational authority. Tag-only changes can affect a new capture without changing
the policy hash. The original key always observes its original operation; a new
capture needs a new key. Failed/partial per-record outcomes remain visible in the
strict [refresh payload](schemas.md#173-offline-refresh-result). Refresh performs
no recovery/repair/prune/cleanup or integrity hashing. Observer departure cannot
cancel it; startup never replays it. Preserve uncertain handles and original state.

`technical=true` also captures the exact publication's
manifest-listed root `README.md` into an independent
[RepositoryCard](schemas.md#181-repositorycard-schema-1). A bounded fresh source
SHA-256 comparison establishes only README provenance; it does not verify the
publication or update integrity confidence. No Hub request or payload download
is added. Card failure uses existing `HFWRN011` warnings and the existing partial
result rules. Publication observation fields and counts retain their original
meaning; there is no card count, refresh flag or additional refresh route.
The exact card read API and bounded inert browser display use this adjunct.
Rendering follows its separate closed presentation policy;
see the [capture and display guide](web-ui/readme-cards.md).

The canonical route identifies this operation kind; its Envelope command is
`catalog refresh`. Existing receipt/result-reference/Envelope versions and fields
remain unchanged. Strict older operation-route clients may refuse the new kind.
Drain and preserve control evidence before any separately approved rollback.

### Candidate content and installed authority

Candidates are at most 1 MiB of UTF-8 TOML; JSON escaping/wrapper overhead still
counts against the server request cap. Explicit `candidate:null` is invalid and
field presence already requires writer authority. Content is never a server
pathname, installed policy, credential value or durable replay body.

Validation separates syntax/policy validity from compatibility with installed
root, UUID, Hub endpoint, token mode, credential name and expected account. A valid
incompatible candidate remains valid but cannot plan. Broken installed policy can
leave compatibility unknown while candidate syntax validation succeeds. Candidate
planning always uses installed Hub authority, captures immutable repository policy
and rechecks compatibility before execution. Neither validation nor planning
installs configuration or grants mutation authority.

### Maintenance requests

Apply acquires the shared lock once, reloads installed policy, compares the admitted
fingerprint and reconstructs its own scope/evidence. Stale policy or newly managed
purge targets refuse before mutation. Quarantine proves the entire named batch;
changed bytes, unknown files, repair evidence or unfinished transactions remain.
Recovery rolls forward only explainable states and preserves ambiguity at exit 20.
Prune/purge preserve the logical commit boundary: restore before it, finish audit/
physical cleanup after it. Canonical cache deletion uses supported APIs; audits
and original manifests remain; empty containers use `rmdir`.

Repair verifies immutable-SHA downloads against original expectations, reverifies
its new exact publication before switching references and retains the previous
locator through the grace period. A SHA/generation alone does not identify a
replacement instance; consumers must retain the exact publication ID and locator.
The current allocator reads retained references rather than the full retained/audit
union required by lifetime-generation invariants. Re-observing a pruned SHA can
assign a fresh generation; whole-repository purge/re-add has the same retained-set
limitation. These routes do not resolve that existing conformance gap.

`maintenance_enabled=false` is restart-only and gates **initialization only**.
Disabled initialization rejects with HFAPI002/403 before body reception or old-key
handling, including retries of previously admitted keys. Original observation stays
available. A valid mismatched root/UUID can be admitted but ends HFARG002/10 without
initialization. Existing/unknown content, unsafe mount or sentinel refuses; sentinel
is written last. Startup, health, recovery and a missing sentinel never initialize.

For a separately authorized disposable scope, a preview request body can be
`{"selectors":["model:retired/model-name"]}` at `/purge-plans`. Apply uses `/purges`
with that explicit scope and a distinct deliberate key after reviewing current
proof. Never send the returned plan as authority. These interface examples do not
authorize operations on an existing production archive.

## Admission, idempotency, and lifecycle

Every keyed job requires a nonsecret `Idempotency-Key`: 1–128 ASCII letters,
digits, `.`, `_`, `~`, `+` or `-`. Invalid values refuse without echo. Generate and
preserve the key before POST. A schema-1 acceptance contains request/archive/
fingerprint identity, the operation receipt, `created` and same-operation status,
result and event links; HTTP 202/Location prove durable acceptance only.

Before execution or 202, persist an atomic restrictive local receipt binding the
credential class, key digest, canonical route/request digest and admitted policy.
Canonical hashing uses deterministic sorted-key JSON over `{route, request}`,
bounded to 8 MiB; object insertion order is irrelevant. Store no raw key, request
body, candidate content, bearer or credential source/digest. Indexes are derived;
receipts are authority. Scheduled observation handles are separate local state.

Bearer key digests remain byte-for-byte SHA256(original ASCII key), with the
existing credential-class namespace. Basic uses SHA256 of
`hfcache\0idempotency\0basic-subject\0v1\0`, followed by a four-byte big-endian
UTF-8 subject length, subject bytes, a four-byte big-endian ASCII key length and
the original key bytes. Validate the unchanged key grammar before hashing or
store locking. This is a private digest preimage, not a printable surrogate key.
No subject/authentication fields or attribution sidecars join strict receipts.

| Condition | Result |
| --- | --- |
| Same namespace/key/route/canonical request, including reordered object keys | Original operation, `created=false`; no fresh policy lookup or enqueue |
| Same binding after policy change or subject-preserving credential rotation | Original admitted identity/fingerprint |
| Same namespace/key with changed request or route | HFAPI012/409 conflict |
| Same key in another bearer class, another Basic subject, or Basic versus bearer | Separate namespace |
| Same Basic subject/key after username/password rotation | Original operation; changing subject selects a distinct namespace |
| Missing/expired history | HFAPI013/404; execution remains unknown |

Lookup uses `GET /api/v1/operations/lookup` with the original key in the header,
never a URL. Every lookup/retry reauthenticates. Lookup uses the caller's bearer
class or Basic stable-subject namespace; known-ID
observation and listing are available to all REST readers/writers under whole-
archive trust. A missing receipt never grants replay authority.

States are `queued`, `waiting_lock`, `running`, `succeeded`, `failed`, `interrupted`.
The exact terminal Envelope carries domain run ID/outcome and exit priority
(40 integrity, then 50 maintenance, then 30 sync). Result HTTP 200 does not imply
successful execution. Interrupted work has no fabricated terminal report.
Events are bounded sequenced application evidence, with `oldest_sequence`,
`truncated` and `next_cursor` exposing retained-history gaps; they are not raw logs.

One FIFO heavy lane defaults to 16 pending entries; metadata has its own bounded
pool. One monotonic waiting deadline spans queue, delegation and lock acquisition;
running domain work may outlast it. Verification admission first proves worker
availability before a new receipt, while matching retries return existing history
without that fresh-only probe. The HTTP process never hashes or starts the worker.
Worker receipt/result identity and digest must match exactly.

Shutdown stops admission and joins owned work before releasing metadata/store/
instance ownership. Restart never replays queued/running requests. Reconcile exact
surviving verifier evidence: recover its durable result or reattach to that live
operation. Unavailable/unsafe/mismatched worker evidence preserves parent history
and closes fresh execution across restarts; metadata observation remains available.
Only trusted missing/interrupted evidence permits interrupted classification.
PID, free lock, elapsed time and observer exit are not executor-termination proof.

Terminal key/result retention defaults to 30 days. Count/byte pressure refuses new
admission rather than evicting unexpired keys or unresolved evidence. Nonterminal
and interrupted receipts reserve maximum receipt/result space and never expire;
terminal records use actual bytes. Preserve unsafe, malformed and unknown-version
records; admission fails closed while healthy IDs remain observable. Delete only
validated owned succeeded/failed history after expiry. See [control-state schemas](schemas.md)
and the [recovery runbook](recovery.md#preserve-four-kinds-of-authority).

## Original-intent dispositions and readiness

The [job recovery contract](job-recovery.md) defines bounded advisory
`GET /api/v1/jobs/readiness`, original-key `GET /api/v1/operations/intent` and
explicit Basic-own-key `POST /api/v1/operations/intent/retire`. Readiness is an
observation, not an execution grant; retirement requires the separately
provisioned protected review described in that contract. Existing receipt,
acceptance, problem and lookup wire schemas remain unchanged. Durable
pre-admission refusals hint closure with `Hfcache-Intent: closed`; only a fresh
validated intent GET proves it. Ordinary problems and missing history remain
unknown. Exact admitted retries preserve their original receipt before any
fresh effect authorization. Retirement requires independent actual-executor and
protected-effect proof, never archive/control/schedule/observer or host-read
permission, and never grants execution authority. Historical retirement retains
the original handles and labels the old outcome unknown. See
[decision 164](adr/decision-164.md) and
[disposition schemas](schemas.md#133-original-intent-dispositions-schema-1).

The browser wire registry declares these three existing endpoints as closed raw
JSON authorities, separate from domain Envelopes and202 acceptances. Readiness
and original-intent responses are clamped to64KiB by the browser transport;
retirement remains an explicit keyed JSON POST through the session controller.
Public disposition decoders expose no namespace/request digests or private
review evidence.

## Wire validation and errors

Wire models are independently strict and versioned. Shared sanitization removes
sensitive keys, known token/signed-URL shapes and registered exact secrets before
rendering; arbitrary unknown strings cannot be identified as secrets. Diagnostics
never echo framework input, raw bodies, exception text or tracebacks.

`ApiProblem` contains exactly `request_id`, stable `code`, safe `message` and
`exit_code`. Every response supplies authoritative `X-Request-ID`, `Cache-Control:
no-store`, `X-Content-Type-Options: nosniff` and a frame-ancestor CSP. Caller request
IDs do not choose correlation. Noncanonical REST trailing slashes refuse without
redirecting or reflecting query text into Location.

| HTTP status | Meaning |
| --- | --- |
| 401 | Missing/invalid/wrong-interface credential; scheme-specific challenge included |
| 403 | Insufficient capability, unsafe Basic request, transport/origin refusal or disabled initialization |
| 404 | Missing resource/history; absence does not prove nonexecution |
| 405 | Authenticated unsupported method, HFAPI007 |
| 409 | Stale cursor/policy, conflicting key, unfinished result or classified read-integrity refusal |
| 413 / 422 | Oversized / invalid strict request |
| 429 | HFAPI021: independent Basic verification capacity or failure throttle; exit20 |
| 503 | Capacity, draining or unavailable executor; HFAPI022 for unavailable protected host authority at Basic admission |
| 500 | Sanitized unexpected failure |

Read-integrity refusals retain their HFVER taxonomy/exit. Client configuration,
authentication and protocol failures exit 10; unavailable/uncertain observation
exits 20. Exact terminal domain results retain their own exits. See the complete
[CLI error taxonomy](cli.md#5-error-and-warning-taxonomy).

### Browser wire boundary

The browser contract registry selects precise payloads by HTTP method, route and
request mode. It preserves the existing ReadResponse, capabilities, acceptance,
operation and domain Envelope shapes. Identical command names do not imply
identical data: repository inventory differs from revision inventory, and
installed configuration validation differs from literal-candidate validation.
Stored operation results are interpreted using their original receipt route and
domain command. The private receipt store is not a public payload.

Generated runtime decoders reconstruct validated values from unknown input.
Serialized response fields must be present; browser decoding does not fill server
defaults. Explicit null, false, zero and omission retain their separate meanings.
Unsupported versions, forbidden fields, inconsistent identities or unaudited
schema/semantic changes refuse. See [schema compatibility](schemas.md#11-validation-summary)
and [contract development](development.md#generated-browser-contracts).

A browser read distinguishes a validated success, failed domain Envelope, HTTP
ApiProblem, protocol failure, transport failure and aborted observation. An HTTP
200 failed Envelope retains its original command, identity, errors and exit
classification. Validated partial failure data is informational; malformed or
unavailable data never becomes an empty inventory, zero capacity or readiness.
Unrecognized diagnostic codes remain text when their enclosing data validates;
raw rejected bodies and exception text are withheld.

The browser collects decoded response bytes under its own hard ceilings:
16 MiB for ordinary responses, 64 MiB for artifact reads, JSON depth 32,
1,000,000 value tokens and 100,000 aggregate object keys. These client ceilings
are independent of server configuration. Duplicate decoded keys, invalid UTF-8,
lone surrogates and unsupported numeric source context refuse. Integer tokens
must have integer syntax and fit both their field bounds and JavaScript's safe
integer range before conversion; an oversized count is unavailable rather than
rounded. Timestamp microseconds and exact publication identity are preserved.
Manifest path collisions use the pinned Python Unicode 16 NFC-then-full-casefold
rule, including canonical-equivalent spellings and full case expansions. The
browser does not substitute its engine's Unicode version or compatibility
normalization. Manifest Unicode processing has a shared 8,000,000-step ceiling;
exhaustion refuses the read rather than dropping files or collision checks.

Named client methods construct only same-origin registered routes under the
validated public prefix. Reads accept AbortSignal and bounded bodies. POST paths
are separate, use the required request metadata and never retry automatically.
Validated operation links cannot redirect to another origin, prefix or operation.
Query identities contain authenticated authority, archive and exact publication
scope; passwords and bearer values never belong in query keys or browser state.

The route-independent browser observation controller retains original keys/IDs
across navigation without introducing a submission endpoint or receipt format.
Its recovery metadata is bounded to32 records/64KiB; restored records are
unverified until authenticated original observation. Basic keys retain their
stable-subject namespace, while manually retained legacy bearer keys remain
unbound legacy references. ID observation does not prove creator/key ownership.
An explicit compatible reconnect can refresh the API instance/authority epoch
without rebinding the original operation's admitted authority. Authentication or
scope changes clear private cached evidence, including a local authentication
generation change whose returned values are identical.

One shared32MiB encoded logical-evidence budget bounds retained browser reads;
it is not an exact heap limit. Observation reads use an8MiB per-response ceiling
clamped to the existing route ceiling (including2MiB cards), two concurrent
reads globally/one per handle, at most three eligible GET retries after the
initial attempt at1/2/4seconds, and at most120 cycles or five minutes. Event
retention is32 events/64KiB per handle with explicit sequence gaps. These bounds
only lower existing client ceilings and add no server setting. Stop observing
aborts local reads, never execution. Unknown, missing, interrupted, partial and
failed results remain distinct; see the [browser recovery guide](web-ui/operations.md).

## Reconnect after lost acknowledgement

1. Retain the original key, route, configured authority and credential class
   (plus the same stable subject when using Basic).
   Do not generate another key or automatically POST again.
2. Run `hfcache --client-config /etc/hfcache/client.toml --json operations lookup -- '<original-key>'`.
   Lookup submits nothing. Once known, preserve the operation ID.
3. Use `operations show ID` or `operations wait --after N -- '<operation-id>'`
   with a finite wait budget. Inspect the exact terminal Envelope and domain exit.
4. HFAPI013 missing/expired or HFAPI015 interrupted history remains uncertainty;
   preserve handles/evidence and follow recovery. Client timeout, disconnect or
   Ctrl-C never cancels accepted work.

HFAPI020 means an unusable POST acknowledgement after transmission may hide
accepted execution. Even a validated retained-key 5xx can follow durable admission.
Keep its taxonomy and warn that work may continue. Client read retries never replay
POST. [Server lifecycle](server.md#restart-and-drain) governs actual executor drain.

## Web UI and administration design

Optional Basic authentication and the indexed `/ui/` navigation/assets/bootstrap
surface preserve existing REST/MCP credential classes and strict public schemas.
The routes below provide protected host status, managed configuration
read/validation/preview, guarded application, exact-publication card reads and
fixed host controls. Availability depends on explicit server configuration,
matching release artifacts and independent protected host permissions.
See [browser setup and tasks](web-ui/README.md), [authentication decision](adr/decision-140.md),
[host/configuration decision](adr/decision-141.md) and
[card decision](adr/decision-142.md).

These surfaces use the
configured public prefix before `/api/v1` or `/ui/`:

| Method/path | Required authority and outcome |
| --- | --- |
| `GET /api/v1/config` | Explicit configuration-read administration capability and protected helper proof; strict nonsecret installed projection and opaque exact-byte base revision |
| `POST /api/v1/config/applications` | Explicit configuration-write administration capability plus protected host policy; keyed admission and guarded helper application, never arbitrary policy paths |
| `GET /api/v1/config/applications/{operation_id}` | Configuration-read capability plus original subject-scoped application key; protected outcome observation without replay |
| `GET /api/v1/repositories/{repository_type}/{namespace}/{name}/publications/{commit_sha}/{publication_id}/card` | REST metadata read; exact retained publication and bounded adjunct only |
| `GET /api/v1/host/status` | Explicit administration-read capability; bounded selected-profile, permissions/reasons, fixed unit/timer and sync-schedule revision facts |
| `POST /api/v1/host/sync-schedule/validations` | Explicit schedule administration capability and host policy; bounded read-only fixed systemd calendar/timespan validation |
| `POST /api/v1/host/sync-schedule/changes` | Explicit schedule administration capability plus protected supported-profile proof; keyed closed action `pause`, `resume`, `replace` or `reset`, with exact expected revision |
| `POST /api/v1/host/sync-observer/stops` | Explicit observer administration capability plus policy; keyed fixed stop with exact expected invocation identity, never job cancellation |
| `GET /api/v1/host/journal` | Explicit administration-read capability plus policy; fixed source, bounded page/cursor, redacted diagnostics rather than job outcomes |
| `GET`/`HEAD /ui/` recognized navigation/assets and `/ui/bootstrap.json` | Basic administrator only, fixed indexed non-archive assets and independent nonsecret UI bootstrap |

Do not add duplicate models/datasets/dashboard/tag CRUD, generic payload/URL,
schedule GET, arbitrary unit/terminal, cancellation, SSE or WebSocket routes.
This prohibition describes the legacy `/api/v1` surface above; the separately
versioned selected Library/Jobs contract below owns its explicit resources,
cancellation and finite event observation.
`host/status` includes the sync schedule and display-only verification timer facts.
Rootless schedule/observer changes remain denied while fixed system-manager
bindings are unproved; supported native positive paths still require acceptance.

[Decision147](adr/decision-147.md) fixes strict asset/HTML/build contract1 and
independent bootstrap JSON schema2,
configured-policy archive identity, compiled build/source binding, route/HEAD/
cache/header behavior and finite protected capture/send budgets. UI bootstrap is
plain typed JSON, separate from the existing Envelope and `/capabilities` schemas;
it grants no archive health or protected host authority. Every UI asset/alias/error
is Basic-only while REST bearer and read-only MCP remain independent. Enabled UI
requires the exact immutable manifest hash and actual installed version/wire
identity before admission; disabled UI reads no asset or mount data.

Public prefix migration rejects leading `//` explicitly. Operation JSON links
retain raw canonical application spelling; only the single Location header is
UTF-8 URI-encoded with the shared path encoder. Both client boundaries compare
that exact encoded header separately from raw links, preserving original keys
and uncertainty/no replay on malformed acknowledgments. Ordinary supported
ASCII/native CLI behavior is byte-identical. Previously accepted Unicode or
unsafe-ASCII server prefixes had invalid/inconsistent header behavior; no old
CLI Unicode support is claimed. The new UI-specific prefix/origin size ceilings
apply only to enabled UI, as documented in [server configuration](server.md).

### Managed configuration form

The new strict `ManagedEditRequest` is `{base_revision, edits}`. Extend existing
validation/planning DTOs with `{managed: ManagedEditRequest}`, mutually exclusive with literal
`candidate`. Installed `{}` and existing candidate forms retain their exact
request canonicalization and response shapes. Legacy plans retain existing
`selectors`; the managed form requires them omitted or empty. The server derives
the exact newly added, enabled or retargeted enabled repository set required by
the existing configuration-preview rule, never a caller subset. Nonempty scope
requires complete Hub sizing and explicit Hub host permission. Empty scope still
requires a successful bound managed assessment after validation, without Hub
contact; this includes tag/settings/removal-only and all-disabled changes. Apply
verifies exact required scope, resolved revisions where sized, and complete
assessment. Existing preview exemptions remain; no new tag-only exemption is added.
Managed forms require explicit configuration administration capability and a new
independently versioned assessment projection; ordinary bearer writer authority
does not grant helper access. Reject unknown fields, explicit nulls where a value
is required, mixed forms and coercions.

`edits` contains at most 256 entries in a closed discriminated union:

| `kind` | Fields and constraints |
| --- | --- |
| `repository-upsert` | `repository`: complete existing strict repository configuration fields; server applies by `(type,id)` |
| `repository-remove` | `repository_type`, `repository_id`: existing grammars; remove configuration only, never retained content |
| `settings-replace` | `settings`: nonempty closed optional field replacements under `storage`, `sync`, `verification`, `repair`; values retain existing strict field constraints |

Each repository identity may be touched only once; there is at most one
`settings-replace`, and every supplied nested settings table must be nonempty.
Editable storage fields are `publication_mode`,
`minimum_free_space_gib`, `minimum_free_space_percent`, `maximum_revisions`.
Editable sync fields are the current documented fields in that table;
verification permits `lock_wait_seconds` and repair permits
`retired_instance_grace_hours`. Algorithm and required hashing remain protected,
as do root/UUID/Hub/credential/server-policy keys.
Resolve edits against fresh installed policy server-side and preserve hidden and
protected fields; do not accept JSON pointers, paths or redaction placeholders.

Read binds the complete installed document, including tag-only changes, to a
strong opaque `base_revision` using a protected stable HMAC key. Do not return
secret-dependent full-document hashes. Application is
`{managed: ManagedEditRequest, preview: {operation_id, key}}`, naming the exact
required successful managed assessment and its original idempotency key. Revalidate original identity, exact
candidate/base, complete required sizing or explicit empty-scope assessment,
server-derived scope and current capability/policy before installation.
A preview reference is evidence, never
a transferable authorization token. Configuration documents remain at most 1 MiB.

Apply follows existing exact candidate/base comparisons under the original config
lock, durable predecessor backup, atomic `0640 root:hfcache` install and exact
post-install bytes/fingerprint confirmation. The lock is released during Hub
sizing. Receipt/helper interruption yields explicit staged, unchanged,
installed_unconfirmed, confirmed, conflict or unknown observations through original handles;
it never causes automatic replay, rollback or evidence cleanup. Generic receipts,
events and results contain no raw configuration or credentials.
Unknown existing candidate/backup evidence refuses application and is preserved.
A known predecessor backup tied to a confirmed helper outcome may be superseded
only after a durable per-operation private copy preserves it; replacing the fixed
backup never deletes uncertain or unexplained history.

### Guarded configuration application and original outcomes

POST `/config/applications` accepts exactly `ConfigApplicationSubmission`:
`{managed: {base_revision, edits}, preview: {operation_id, key}}`. Supply a new
application `Idempotency-Key`, distinct from the preview key. Every change,
including an empty sizing scope, requires the original successful complete
managed assessment for the same exact base, candidate and derived scope.
The preview/key confer no permission. Admission and queued execution recheck the
current configuration-write grant, independent host policy, protected authority
and exact candidate identity; nonempty scope also requires Hub permission.
Apply performs no Hub request and never repeats the preview.

HTTP202 returns the ordinary original operation receipt. Durable admission and
a fixed transmission-intent event precede helper effects. Canonical request data
is represented by its digest; raw configuration, credentials, preview keys and
private helper diagnostics never enter generic receipts/events/results. A
matching duplicate key returns the original receipt before new helper preparation;
conflicting data refuses. The fixed helper performs one guarded application under
the original configuration flock. An existing operation ID is observe-only,
including another identical apply request. No restart or observation replays it.

GET `/config/applications/{operation_id}` requires configuration-read capability
and the **application's** original `Idempotency-Key` under the same authenticated
subject. It returns an Envelope with command `config outcome` and strict
`ConfigApplicationOutcome` data: `schema_version`, `archive_id`, `operation_id`,
`request_digest`, nullable `base_revision`, nullable `candidate_revision`, nullable
`config_fingerprint`, `state` and `pending`. The three nullable identities are
all present or all null; states other than `unknown` require them. States are
`staged`, `unchanged`, `installed_unconfirmed`, `confirmed`, `conflict`, `unknown`.
These are independent host observations, not new generic receipt states.
Only `confirmed` with `pending=false` establishes a completed application.
An interrupted generic receipt remains interrupted even when its original
protected outcome proves confirmation. A later legitimate configuration change
does not invalidate authenticated historical confirmation.

Missing/corrupt/unknown private history, unresolved outcomes or a surviving
pending marker block new applications. Reads create no state or lock and perform
no repair. Do not resubmit with another key, roll back automatically, remove the
marker, discard a backup or clean private history to unblock work. Preserve the
original receipt/key and follow the [configuration recovery procedure](web-ui/configuration-and-tags.md#observe-an-interrupted-application).

### Managed configuration read and assessment responses

GET `/config` has no query/body parameters and requires configuration-read
administration plus independently provisioned configuration permission. The API
passes its immutable lifespan archive ID and root as comparison-only values in
the same freshly peer-authenticated private `config-read` exchange. Existing
check order remains: valid supported/guarded status and binding, permission,
then profile and exact archive tuple. Unproved status yields503; denied
permission yields403 before tuple comparison; an otherwise valid mismatched
tuple yields503. No preceding status exchange, reused authority or caller-selected
filesystem read is needed. It returns an ordinary authenticated read wrapper
whose command is `config read`; `data` is
independent schema1 with `archive_id`, `base_revision`, `editable`,
`editable_fields` and `protected_fields`. `editable` has complete repositories
and only the eleven supported settings, with defaults materialized. Metadata lists
fixed editable paths and protected `{field,description}` entries without values.
No raw TOML, Hub/credential values or full-document hash is returned.

Managed validation requires configuration-write administration and configuration
permission. Its `config validate` data is independent schema1 with `archive_id`,
`base_revision`, `candidate_revision`, `required_selectors` and `valid=true`.
Malformed edits refuse as requests; legacy literal syntax/authority results keep
their existing shapes. `candidate_revision` is a domain-separated opaque HMAC,
not a content hash. Upsert is a complete repository replacement with the existing
defaults; remove requires a configured identity. No edit can replace protected
fields. Canonical TOML reconstruction discards comments/formatting, uses fixed
ordering/escaped strings and obeys the1MiB whole-document limit. Full original
bytes, including comments/tags, determine base identity.

A managed plan still returns202 with the existing original operation handle.
Its terminal `plan` data is independent schema1 with those same bound identities,
`required_selectors`, `complete` and nullable `sizing` (the existing strict plan
projection). Empty scope succeeds with `complete=true,sizing=null` and no Hub
permission/contact. Nonempty scope requires fresh explicit Hub permission and
all required repositories completely sized; missing/failed sizing never yields
complete acceptance. The runner rechecks the full-byte base and all protected
authority after queue waiting, before any Hub access. Generic records contain no
raw base/candidate. A stale base yields `HFAPI007` conflict, including a classified
failed original operation if the change occurred after admission.

Read-only preparation uses one descriptor-pinned capture and bracketed exact
revalidation, creating no lock/candidate/backup/outcome. Persistent staging and
installation still require the original configuration lock. A duplicate POST may
refuse after base/policy changes; retain its original key/ID and read observation
routes instead of submitting another preview. Validation and planning install
nothing. See [managed reconstruction](adr/decision-153.md) and the
[configuration guide](web-ui/configuration-and-tags.md).

### New presentation and host bounds

`GET /api/v1/repositories/{repository_type}/{namespace}/{name}/publications/{commit_sha}/{publication_id}/card`
accepts no query parameters or body selectors. It requires normal REST read
authority: reader, writer or Basic administrator; MCP credentials do not grant
REST access. No archive-write or protected host-helper permission is needed for
this read. Use the configured public prefix as for other REST routes.

The ordinary read wrapper has command `card read`, `next_cursor: null` and a flat
strict [RepositoryCardRead schema 1](schemas.md#card-read-projection-schema-1)
in `envelope.data`, not a nested card object. Archive/repository/SHA/publication/
generation, manifest identity and source identity bind the exact selected retained
publication. A current-pointer change cannot select another card. Missing retained
ref, a valid ref naming another publication, or a missing requested manifest/tree
returns404 without falling forward to current or a repair replacement. Orphan
card/manifest files do not authorize a read.

A missing adjunct returns200 with `state=not_captured`; it creates no record.
`captured_at`, `presentation_version`, `markdown` and `presentation_sha256` are
null and diagnostics empty. Its source path/expected digest come only from the
manifest, or are both null when no root README is listed. A stored `absent` card
instead records an actual capture finding no manifest-listed README. The other
stored states remain explicit; only `present` carries sanitized Markdown and its
matching UTF-8 digest. A present empty string is valid.

Malformed authoritative metadata is classified `HFVER007`/`HFVER008`; corrupt,
unsafe, unknown-version or mismatched adjuncts are `HFVER007`, not successful
empty content. Metadata/parser work exhaustion is `HFAPI005`. The API rechecks
retained ref/manifest identity after reading the adjunct and refuses unsafe
presentation or any output sanitization that would change its body/identity while
retaining an old digest. The typed browser client binds the exact request identity
and verifies present-body SHA-256 with native WebCrypto before exposing data.

Presentation UTF-8 and JSON-string bytes each fit1MiB. The complete encoded read
response fits the smaller of configured `max_response_bytes` and2MiB, checked
before headers; response overflow returns413. Reads share the normal bounded
metadata pool and lease through encoding, response completion and disconnect;
cancelling an observer cannot release a still-running worker's slot. Responses
retain `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.

Card GET reads adjunct and authoritative metadata only. It never opens README or
other file payloads, acquires the archive writer lock, resolves Hub credentials,
contacts Hub, writes, refreshes or verifies publication content. There is no raw
README, HTML or general file endpoint. The browser displays this validated
presentation through its separate bounded inert rendering policy. See the
[read procedure](web-ui/readme-cards.md#read-one-exact-publication) and
[repository README view](web-ui/readme-cards.md#read-a-card-in-repository-details).

Calendar expressions are one nonempty printable ASCII line, at most 4096 bytes,
without backslash; delay is a printable ASCII line at most 256 bytes without
backslash. Only `replace` carries them. Journal source is `sync-observer` or
`verify-observer`, with at most80 projected entries,64KiB displayed text and a
512KiB encoded page. The bounded opaque cursor selects no arbitrary filter,
unit or path. Helper protocol is independently
versioned, closed and peer-verified; its absence is unavailable, never fallback.

Basic browser authentication and effective permission/bootstrap context use
separate schemas. Existing bearer credentials, fourteen read-only MCP tools,
public operation credential-class grammar and strict capabilities remain unchanged.
Unsafe Basic requests require exact configured Origin, JSON and a non-simple
application header; nonbrowser bearer no-Origin behavior remains compatible.
No UI fallback may consume REST/MCP paths or errors. See [server configuration
design](server.md#web-ui-design-and-current-availability) and
[browser security](security.md#browser-administration-design).


### Fixed host actions and original outcomes

The following separately typed administration routes preserve existing bearer,
MCP, HostStatus1 and operation-receipt schemas. Every route authenticates the
Basic administrator before decoding input. The online API remains unprivileged;
actual effects require the independently provisioned protected native helper.
Read [host administration](host-administration.md#fixed-schedule-observer-and-journal-operations)
and the [exact independent schema](schemas.md#188-fixed-host-action-projections-schema-1).

| Method and path under `/api/v1` | Capability and behavior |
| --- | --- |
| GET `/host/sync-observer` | HOST_READ; dedicated host binding, two effective grants/reasons and exact original observer tuple, or explicit inactive/unavailable. |
| POST `/host/sync-schedule/validations` | SCHEDULE_WRITE and protected schedule grant; bounded fixed systemd-analyze only, no keyed admission or write. |
| POST `/host/sync-schedule/changes` | SCHEDULE_WRITE and protected schedule grant; required Idempotency-Key, closed pause/resume/replace/reset body with exact expected revision. |
| GET `/host/sync-schedule/changes/{operation_id}` | HOST_READ and original Basic subject/key/route lookup; read only the independently durable helper outcome. |
| POST `/host/sync-observer/stops` | OBSERVER_STOP and protected observer grant; required Idempotency-Key and exact boot/invocation/MainPID/start tuple; signal only that original pidfd. |
| GET `/host/sync-observer/stops/{operation_id}` | HOST_READ and original Basic subject/key/route lookup; read only original stop outcome, never resend SIGTERM. |
| GET `/host/journal` | HOST_READ; exact source sync-observer or verify-observer, optional opaque cursor and limit1..80 (default80), no extra queries. |

All other routes in this table reject queries. Validation accepts exactly
`on_calendar` and nullable `randomized_delay_sec`; invalid systemd syntax refuses
without changing a schedule. Schedule change accepts action/expected_revision,
with calendar/delay required only for replace. The helper rechecks the full-byte
revision under its independent original lock, preserves the predecessor, then
publishes stored-file and manager outcomes separately. Replace/reset reload and
restart only an already active timer. Pause/resume change activation only, never
enablement. A Persistent timer may catch up immediately on resume/restart.

Only the two keyed effect routes use the bounded host lane (one executing plus
one queued); their startup/drain ownership is disjoint from the unchanged domain
lane. No host action acquires the archive flock, controls the API/worker/target
or changes verification scheduling. The API durably records transmission intent
before its sole helper handoff. A lost/invalid post-handoff reply interrupts that
original receipt without invented completion or replay. Original helper outcomes
and API receipts remain distinct; only confirmed/unchanged with no pending guard
can establish current host-effect certainty. Conflicting keys, stale expected
revision/invocation, unproved profile, unsafe drop-ins and changed protected
policy refuse. Missing history remains unknown and blocks another effect.

Original-outcome GETs require observation authority and the exact original key,
not a fresh effect grant. They cannot clear markers or change stored receipts.
Retain the two effect routes' records for original reconciliation, like existing
configuration applications. Response wrappers have the configured exact archive
and nullable policy fingerprint only on these named helper read routes; generic
fingerprint validation is unchanged. Journal output is finite redacted diagnostic
text, never an operation result or a command. Guarded rootless schedule/observer
remains profile-unproved, without redirecting system control to a user manager.

Native observer permission additionally requires the explicitly provisioned
confined observer domain, fixed indexed context fragment and dedicated SDK-state
label. Missing proof returns observer denied/profile-unproved before admission;
it leaves a separately proved schedule grant usable. An actually observed
original tuple is identity evidence even when stop permission is denied. No
caller domain/context field or implicit provisioning is accepted.


A durably proved pre-effect refusal returns the original typed `unchanged`
outcome with exit10/HFAPI007, not successful application. In a stale schedule
case, stored_revision is the actual current revision and may differ from the
original expected value. File and manager evidence prove no effect; the pending
guard is absent. This known failed result leaves the host lane usable while
retaining the original receipt/key. Unknown or possibly transmitted effects
remain interrupted and blocking, with original-key observation only.

## Indexed read profile

The indexed contract uses `/api/v2` and an independent schema-2 wrapper. It must
be negotiated explicitly; strict v1 clients continue using the legacy routes.
This section defines the indexed transport boundary; enabling it requires the
matching server and client implementation. No v1 command, configuration,
operation or diagnostic route changes authority.

| Indexed GET path | Result |
| --- | --- |
| `/read-profile` | Schema/profile capabilities and startup-pinned scope; no archive I/O |
| `/library` | One SQL snapshot of search rows, requested facets, counts and coverage |
| `/catalog/search`, `/catalog/facets` | Same indexed predicates and scoped coverage |
| `/catalog/repositories/{type}/{namespace}/{name}` and `/variants` | Exact observed catalog detail and bounded variants |
| `/status`, `/repositories`, `/repositories/revisions` | Last-observed status and configured/archived inventory |
| `/health` | Collector/target observations, never live mount proof |
| `/verification/estimate` | Previously computed estimate and assumptions, or explicit unavailable |
| `/runs`, `/runs/{run_id}` | Imported original report identities and bounded entries |
| `/repositories/{type}/{namespace}/{name}/references/{revision}` | Observed current or retained SHA reference |
| `/repositories/{type}/{namespace}/{name}/manifests/{sha}/{publication}` | Exact imported manifest evidence |
| `/repositories/{type}/{namespace}/{name}/publications/{sha}/{publication}/files` and `/dependencies` | Separate bounded immutable collections |
| `/repositories/{type}/{namespace}/{name}/publications/{sha}/{publication}/card` | Exact imported inert card observation |

The `/read-profile` handshake returns exactly `schema_version=2`,
`profile="indexed"`, `read_schema_version=2`, `controller_id`, `archive_id`,
`target_id="default"` and `capabilities`. Capabilities is the fixed ordered array
`["library","catalog","inventory","publications","reports","status","estimate"]`.
Both UUIDs use canonical lowercase spelling. The handshake describes supported
read contracts, not projection readiness or archive availability. It is available
before the first import and performs no archive I/O. Unknown fields, versions or
capabilities refuse in strict clients.

The authenticated UI bootstrap includes `read_profile`, containing that exact
descriptor in indexed mode and null in legacy mode. It binds the configured
archive identity before any metadata read. `paths.api_base` and
`rest_api_schema_version=1` continue identifying legacy command and observer routes.
Selected Library/Jobs and indexed metadata use the same trusted effective prefix
followed by `/api/v2`.

`type`, `sha` and `publication` retain their existing domain grammars. Existing
strict filter, page-size, query/body/path, auth and response-byte limits apply.
Every metadata success has `schema_version=2`, `request_id`, `observation`,
`envelope`, and nullable `next_cursor`. Observation fields are controller/archive
UUID, target `default`, positive `catalog_generation`, imported policy and curation
SHA-256 identities, `last_complete_reconciliation` and `observed_at` times for
inventory, metadata, reports, health and policy. Nullable times mean unobserved.
Freshness `state` is `initializing`, `current_as_observed`, `refresh_pending`,
`stale` or `unavailable`; coverage is separately `complete` or `incomplete`.
Every usable generation requires imported policy/curation identity, successful
inventory/policy observation times and a complete coherent reconciliation time.
A completed reconciliation can still expose incomplete technical evidence; it is
not a claim that every optional artifact was present or supported. Health/report
times may remain null. These states do not authorize archive mutation or certify
physical file existence.

Before initial collection produces a usable generation, reads return
503/HFAPI024. An unavailable index returns503/HFAPI009. Missing usable data
never becomes a successful empty response. Failed scans preserve previous rows with stale
or incomplete qualification. Unknown read versions refuse. One SQL read transaction
binds each result's rows/counts/facets/coverage to a generation. Cursors bind route,
normalized query, target, ordering and generation; an obsolete generation returns
409/HFAPI007. Encoding is bounded and malformed continuations refuse. No request
hashes the full catalog or performs archive/Hub work. Health changes alone do not
invalidate catalog cursors. Rows withheld by current visibility cannot contribute
to matches, counts or cursor positions. The token contains an authenticated
binding to the normalized query and a visible position.

The Library result data has `search`, `facets` and `rows`. `search` carries the normal
catalog page, whole-scope coverage and total matches. `facets` maps requested
facet names to bounded first panels from that same SQL snapshot. Each panel's
`total_matches` describes all visible facet values. Request another facet page
through `/catalog/facets`. The Library continuation advances its search page.
Select up to four distinct panels with repeated `facet` arguments, for example
`/api/v2/library?facet=tag&facet=format&limit=25`.

`rows` has one entry in the same order for every `search.entries` identity.
Each row carries `repository_type`, `repository_id`, nullable `inventory`, compact
`status`, `current_revision` and `representative_revision`. Status contains only
`last_run_status` and `verification_state`. Inventory preserves configured/enabled
and retained-count facts. Revision facts bind their exact SHA/publication and
generation, including when a retained representative differs from current.
Null means unavailable or withheld. These compact facts share the Library SQL
snapshot and contain no retained-publication collection.

Manifest metadata is an exact header projection with `source_digest` and
`tree_base`. Files and dependencies are separate bounded collection pages with
the original manifest header, collection name, entries and total. Run pages
retain original `source_name` and `source_digest`. Requests for withheld exact
evidence return a classified refusal. These pages are metadata
observations. Use the [consumer verification workflow](consumers.md) to obtain
and verify the complete durable manifest.

An indexed continuation is scoped to the authenticated reader, generation,
normalized filters and effective page size. The controller also rejects tokens
issued by an earlier server lifespan or visibility scope. Restart from the first
page after the stale-cursor response. Public policy/curation identities identify
the imported version in that same authorized scope. Original archive digests
stay in the underlying evidence.

Indexed cursors remain bounded opaque strings. Their emitted URL-unreserved
presentation excludes accidental recognized credential shapes in random MAC
bytes; both previous and current complete canonical presentations decode with
the same format/MAC/scope rules. Mixed or tampered encodings refuse. Clients must
pass cursors unchanged and never decode them. This does not relax response privacy,
change indexed schema2 or grant MCP mutation/job capability.

## Database job authority contract

The [durable job contract](jobs.md) defines atomic admission, principal-bound
idempotency, immutable execution intent, cancellation and sequenced observation
for the database authority profile. Select it through the qualified
[authority transition](database-authority.md). SQL configuration and Library-job
adapters are described below; worker execution requires its independent qualified
profile. Legacy routes/receipts retain their schemas and non-resuming behavior.
Selected compatibility paths observe exact known original requests or refuse new
work in that namespace. They never revive a legacy request as a durable job.

### SQL Library resource requests

These routes require the controller-owned resource service; absent authority returns503 and
never falls back to TOML. They preserve schema-1 ReadResponse/Envelope framing,
return committed resource values rather than job admission, and add no MCP tools.
GET requires `config-read`; POST requires `config-write` before body parsing.
Ordinary bearer write capability does not grant either administrative capability.
Basic requests retain the existing Origin/JSON/request-intent and body limits.

| Method/path | Request | Envelope data |
| --- | --- | --- |
| GET `/api/v2/library/entries` | Optional `limit`1–100 and canonical whole-repository `after` selector | `entries`, `next_cursor` (selector or null) |
| GET `/api/v2/library/entry` | Exactly `type` and `id` | `version`, `repository`, `removed` |
| POST `/api/v2/library/entries/save` | `expected_version`, complete `repository` | Committed entry resource |
| POST `/api/v2/library/entries/remove` | `expected_version`, `repository_type`, `repository_id` | Versioned removed entry |
| GET `/api/v2/library/policy` | None | `version`, `policy` |
| POST `/api/v2/library/policy` | `expected_version`, complete `policy` | Committed policy resource |
| GET `/api/v2/library/export` | None | Schema-1 policy/repositories interchange |
| POST `/api/v2/library/import` | Schema-1 policy/repositories interchange | Initial committed interchange |

Entry replacement uses strict RepositoryConfig fields/defaults and normalized tags;
unknown/protected fields and invalid types return422 without echoing invalid values.
Interchange has at most10,000 unique repositories and8MiB before normal transport/
SQL budgets, which may be lower. Import is initial-only; existing state returns409.
Stale versions return409 without new versions/audit. Policy concurrency is separate
from entry concurrency. A removed identity remains readable with its tombstone
version and requires that version for recreation. Save has no hidden job/delete.

Entry lists sort by `(type,id)` and use bounded live keyset paging. Pass `next_cursor`
as the next request's `after`. Each page observes current intent; concurrent edits
can change later pages. This configuration resource list does not replace the
versioned indexed inventory/freshness contract. Duplicate or unknown query keys,
SHA-qualified `after` and invalid limits refuse. Output keeps existing privacy and
response-byte guards. Once the SQL owner is attached, legacy managed configuration
reads/previews/installations refuse instead of presenting or installing stale TOML;
original outcome GETs remain available. A validated fresh generic legacy command
with no original admission or closed disposition refuses503/HFAPI009 before host
helper authorization or legacy refusal bookkeeping, for both Basic and bearer
requests. Selected authority never appends a legacy receipt, event or permanent
refusal merely to reject that request. Exact original duplicate observation,
request-binding conflicts and closed-disposition reads retain their existing
namespaces; use the explicit durable jobs interface for new work.

A credential-registry change between encoding and the worker handoff withholds
the resource response with503/HFAPI009. A Save can already have committed when its
acknowledgement is withheld; read the resource to establish its current version
before submitting a reconciled edit. The response never substitutes redacted
values as replacement configuration.

Protected host diagnostics and exact original outcomes retain their independent
fixed helper authority. Selected authority refuses all new legacy host effects,
including observer-stop. Their drain/freeze and application schedule handoff are
required by the migration contract; resource attachment alone does not perform it.

### SQL Library-job requests

These adapters require the controller-owned SQL job service and fail closed when
it is absent. Sync,
saved-intent Plan and explicit revision verification are admitted commands; this surface does not select
a worker, start execution or grant protected host effects. Legacy request formats
and key digests remain unchanged and cannot be silently promoted into this lane.

| Method/path | Authorization | Request/result |
| --- | --- | --- |
| POST `/api/v2/jobs/syncs` | write | Explicit schema1/jobs-v1 or guarded schema2/jobs-v1; durable job acceptance |
| POST `/api/v2/jobs/plans` | read | Explicit schema1/jobs-v1 selection; saved intent only, no candidate TOML or managed installation |
| POST `/api/v2/jobs/verifications` | write | Explicit schema1/jobs-v1, mode revision and canonical TYPE:ID@SHA; private offline verification |
| GET `/api/v2/jobs` | read | Bounded current jobs, optional limit/after job ID |
| GET `/api/v2/jobs/lookup` | read | Original key in Idempotency-Key header; principal-scoped job observation |
| GET `/api/v2/jobs/{job_id}` | read | Frozen intent, normalized items and current authoritative job state |
| GET `/api/v2/jobs/{job_id}/history` | read | Bounded retained events and compact terminal summary, with explicit history expiry |
| POST `/api/v2/jobs/cancellations` | write | Explicit schema1/jobs-v1 and job_id; keyed recorded cancellation, HTTP200 metadata |
| GET `/api/v2/jobs/cancellations/keys` | read | Original cancellation key in Idempotency-Key; principal-scoped observation |
| POST `/api/v2/jobs/retries` | write | Explicit schema1/jobs-v1 and source_job_id; keyed failed-item child admission, HTTP202 |
| GET `/api/v2/jobs/retries/keys` | read | Original retry key in Idempotency-Key; principal-scoped child lookup |

Job-admission POST acknowledges202 only after the FULL-durability job/spec/items/binding/first
event transaction commits. Acceptance identifies the job, whether it was created
or safely coalesced, and projected status/history links; Location names that job.
The request key grammar is unchanged, but jobs-v1 hashing is separately scoped to
authentication method, credential class and stable subject. Raw keys/tokens are
never persisted. Same-key conflicting command/body returns409/HFAPI012. A stale
configuration snapshot returns409/HFAPI007 without a binding or partial job.

Guarded Sync schema2 has exactly `schema_version`, `namespace`, `selectors`,
`expected_entries` and `expected_policy_version`. Each expected entry has exactly
`selector` and positive safe-integer `version`; its unique selector set must equal
the explicit selected scope when entries are supplied. Empty expected entries
require a positive safe-integer policy version; otherwise policy version may be
null. At least one constraint is required. Selectors/expected entries are canonical
sorted; duplicate expected entries refuse. Save and sync sends the accepted entry
version. A concurrent edit refuses409/HFAPI007 without admitting changed work.
The complete schema2 request is hashed for its key, while execution freezes the
existing normalized schema1 request and actual immutable entry/policy values.
Existing schema1 hashes/specifications remain valid, including old-key observation
after later configuration edits. Retries continue frozen historical intent.

Verification freezes current product policy and the exact revision selector. It
does not require a configured Library entry or inspect the archive at admission.
Its execution scope is distinct from Library selection and has zero transfer
items. Full/new/estimate modes, caller paths and candidate configuration are
refused by this adapter. The worker binds the exact publication before hashing.

Fresh admission retains no callable or in-memory queue authority. Missing/expired
legacy history is not permission to execute. Current SQL job discovery and outcome
observation do not require browser storage or importing a legacy original handle.
See the [job contract](jobs.md#transactional-library-job-admission) for snapshot,
coalescing, capacity, attribution and retention rules.

Cancellation acceptance records the action and current job; it does not prove a
running owner stopped. A queued job cancels in the same transaction. Running or
uncertain effects retain `cancel_requested` or Needs attention until safe stop
and effect evidence permits completion. A publication that already committed can
finish successfully after cancellation was requested. Cancellation and retry keys
have separate permanent principal/action namespaces. Matching duplicates observe
the original action; a changed body refuses409/HFAPI012.

Retry accepts only a terminal failed Sync with validated failed-item original
evidence and resolved pins. It admits a linked child containing those historical
failed entries, policy and exact SHAs; successful siblings remain with the parent.
It never resolves a newer upstream head or edits the parent outcome. A fresh Sync
is the separate operation for a new revision. Admission and original key binding
are atomic with the child's first event. Unknown effects do not qualify for retry.

### Durable job progress and events

The selected SQL job service additionally exposes these whole-archive REST READ
observations. MCP retains its fourteen existing tools and gains no event feed.

| Route | Meaning |
| --- | --- |
| GET `/api/v2/jobs/{job_id}/progress` | Coherent current header/items, latest attempt/worker heartbeat, exact measurements and event-retention position |
| GET `/api/v2/jobs/{job_id}/events` | Ascending bounded events after a safe integer sequence; optional expected execution epoch and limit |
| GET `/api/v2/jobs/{job_id}/events/stream` | Authenticated finite UTF-8 text/event-stream with durable scoped IDs, snapshots and explicit resync |
| GET `/api/v2/jobs/{job_id}/result` | ReadResponse carrying the exact original committed domain Envelope with its original run/command/exit identity |
| GET `/api/v2/jobs/{job_id}/outcome` | Compact aggregate state, item/attempt provenance, nullable retry_of and explicit original-result availability |
| GET `/api/v2/jobs/{job_id}/attempts/{attempt_id}/result` | Exact original Envelope for that sealed attempt's immutable subset |

Byte values/totals are canonical unsigned 64-bit decimal strings; unknown totals
are null. Existing numeric wire rules are unchanged. Event IDs bind job ID,
execution ID (or unclaimed) and sequence. `Last-Event-ID` must match this route;
conflicting cursor inputs and ahead-of-head sequences refuse. An epoch change,
retained-prefix gap or expired history returns explicit resync information and
no pretend-complete event page. `/history` retains its bounded legacy shape.

The JSON event route accepts `after` from 0 through 9007199254740991, `limit`
from 1 through 100 (also bounded by configured metadata limits), and optional
`epoch` containing the last execution ID or literal `unclaimed`. The stream
accepts the same bounded query fields or a scoped `Last-Event-ID`; combining
that header with `after` or `epoch` refuses422/HFAPI006. An ahead-of-head cursor
also refuses422/HFAPI006. An explicit changed epoch returns `epoch_changed`
resync before interpreting its old sequence. With no cursor, the stream anchors
at the initial snapshot's event sequence and follows subsequent commits.

Streams emit typed job events with IDs, coherent snapshot controls without IDs,
explicit resync/end controls and comment keepalives. Only committed result reads
establish the original outcome. Pending/uncertain result availability refuses
409/HFAPI015. Expired verbose results refuse410/HFAPI025 while their compact
terminal summary remains available; this does not make the job's outcome unknown
or authorize replay. Unsafe result evidence refuses without rewriting it.

The aggregate distinguishes `whole_job`, `partial_only`, `not_produced` and
`expired` original availability. `not_produced` means no original result committed
in this authority; it is not proof that execution never began. Queued cancellation
and artifact-reconciled outcomes can have no original Envelope. `/result` remains
whole-job original only; an available partial result is read through its exact
attempt route. A successful metadata read does not establish domain success.

The fixed stream budgets are documented in [jobs](jobs.md#advanced-event-observation).
Every poll copies and encodes bounded SQL data before releasing its short metadata
lease; network sends/waits hold none. New frames require current privacy proof.
Authentication is checked on each new HTTP connection. A lost stream reconnects
through fresh authenticated snapshot/event reads, never a repeated POST.

### Desired SQL schedules

These resources require Basic configuration administration and the selected SQL
service. Ordinary bearer writer and all MCP credentials cannot administer them.
They edit desired state; actual firing additionally requires a fresh separately
provisioned scheduler qualification. No resource edit, import, controller resume
or restore can open that protected gate.

| Method/path | Request/result |
| --- | --- |
| GET `/api/v2/schedules` | Optional include_deleted boolean; at most64 schedules |
| GET `/api/v2/schedules/{schedule_id}` | Current immutable revision and principal |
| PUT `/api/v2/schedules/{schedule_id}` | Explicit schema1, expected_version and complete definition; create expects0 |
| DELETE `/api/v2/schedules/{schedule_id}` | Empty body and expected_version query; append disabled tombstone |
| GET `/api/v2/schedules/{schedule_id}/decisions` | Immutable due decisions, optional limit1..100 |

IDs are canonical32-character lowercase hexadecimal. Unsafe Basic requests retain
the existing exact-Origin/non-simple-header boundary; PUT requires JSON and DELETE
has no body. CAS conflicts refuse rather than overwriting a revision. Calendars
specify daily or weekly cadence, minute HH:MM, sorted ISO weekdays for weekly,
explicit IANA timezone, gap skip, first fold, and skip/latest misfire policy.
Create/edit/resume consume no past due interval. Imported source text/digest
remains visible and disabled pending an authorized conversion and separate
operator transition. See [schedule operation](operations.md#scheduling-and-capacity).

## Storage resource profile

Enable the protected [storage resource configuration](configuration.md#storage-resource-profile)
only on a selected database-authority installation. The `/api/v3` resource
namespace leaves existing v1 commands, v2 indexed reads and strict v2 Library/job
bodies unchanged. An unavailable profile returns503; it is not an empty target
registry. All paths retain the installation's public prefix and existing
authentication, request-size, response-size and no-query-on-POST rules.

Target and placement reads require Basic `config-read`; edits require Basic
`config-write`. A bearer writer has no configuration-administration grant.
Authorization for every recognized mutation, including target-specific edit/bind,
precedes body reception. Matched storage mutation routes with noncanonical IDs or
path aliases then refuse before receiving a body, including control-character
aliases admitted by the framework's route matcher.
`GET /api/v3/jobs/{job_id}/storage` instead requires ordinary REST READ, consistent
with whole-Library job metadata trust. MCP retains
exactly fourteen read-only tools and gains no target administration operation.

These resources use the existing schema1 `ReadResponse` envelope with independently
defined payloads. Its outer archive UUID remains the original compatibility
anchor; a target payload names its own exact archive UUID. Consumers must not use
the outer UUID, a friendly name or the mutable default to reinterpret a target.
The profile payload has integer `schema_version=1`,
`profile="storage-targets-v1"`, `controller_id`, `original_archive_id`, stable
`original_target_id="default"`, `provider_policy_version` (nullable) and these
explicit capability flags:

| Flag | Meaning in this resource package |
| --- | --- |
| `registration_available` | A protected approved-binding policy was loaded at startup |
| `library_destinations_available` | Versioned desired-placement resources are exposed |
| `provider_operations_available` | The selected provider shares this SQL target owner and has a fresh admission observation |
| `target_aware_execution_available` | The job executor shares the target registry’s SQLite authority and has workers for both Sync/Plan and Verify |

With no loaded approved policy, registration refuses503/HFAPI023 while existing
SQL reads remain usable. With a policy loaded, an unknown binding refuses422/HFAPI006.
Neither refusal commits a target or changes the allowlist.

### Target resources

| Method/path | Request/result |
| --- | --- |
| GET `/api/v3/storage-targets/profile` | Resource identity and capability flags above |
| GET `/api/v3/storage-targets` | At most256 targets, current default ID/version and approved binding choices |
| GET `/api/v3/storage-targets/{target_id}` | Current target version, spec version, lifecycle, safe binding metadata and observed health |
| POST `/api/v3/storage-targets` | `name`, canonical `expected_archive_id` and approved `binding_id`; return the server-assigned target identity |
| GET `/api/v3/storage-targets/{target_id}/spec-identity` | Current `target_id`, `archive_id`, resource `version`, `spec_version` and verified immutable `spec_digest` from one local database snapshot |
| GET `/api/v3/storage-targets/{target_id}/actions` | Exact spec identity plus `initialize_available` from current native provider readiness, the approved binding and this target’s SQL state. The selected account still needs write permission, and submission rechecks every prerequisite. |
| POST `/api/v3/storage-targets/{target_id}/edit` | `expected_version`, `name`, complete `desired_state` |
| POST `/api/v3/storage-targets/{target_id}/bind` | `expected_version`, `expected_spec_version`, approved `binding_id`; bind only the unbound original target |
| POST `/api/v3/storage-targets/default` | Default-selection `expected_version`, `target_id`, `expected_target_version`; return the updated default and targets |

This example registers `archive-b` after approval by protected deployment policy.

```json
{
  "name": "Development B",
  "expected_archive_id": "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d",
  "binding_id": "archive-b"
}
```

Clients cannot submit server/export text, mount options, policy bodies, host paths,
shell commands or Ready observations to these endpoints. Unknown fields refuse.
Registration and destination Save are local SQL transactions: they neither open
the target nor initialize it. A new or unbound target reports `unchecked`, with
no invented successful observation. Fully specified approved binding metadata
is distinct from an actually validated mount. Provider realization remains a
separate capability and a missing sentinel never grants initialization authority.

Resource and default versions are positive safe integers. A stale optimistic
version refuses409 rather than overwriting another edit. Target IDs and archive
UUIDs remain stable; rename/default changes preserve accepted work and locators.
Binding the original target requires its exact protected original binding and
drained work. A bound binding is immutable. Lifecycle is enabled, draining,
disabled or retired. The selected default must remain enabled. Choose a different
enabled default before draining that target. Drain closes new admission. Disable
and retirement guard accepted or uncertain jobs and provider operations and
preserve referenced identities, publications and old copies. Unmount is a
separately admitted provider action.
See [Storage targets](storage-targets.md#disable-or-retire-a-destination).

### Provider admission and observation

| Method/path | Request/result |
| --- | --- |
| POST `/api/v3/storage-targets/{target_id}/operations` | Required principal-scoped `Idempotency-Key`; exact `expected_version`, `expected_spec_version`, `action` and optional initialization confirmation; return202 with an operation observation and `Location` |
| GET `/api/v3/storage-operations/{operation_id}` | Current durable operation observation; config-read permission |

Admission requires config-write before receiving a body. These handlers perform
only bounded local SQL work; they never open a target, call the storage provider,
mount, inspect NFS or wait for realization. The separately selected provider
controller executes accepted work outside HTTP workers. With no selected provider
admission owner, both endpoints refuse503/HFAPI023; target reads and edits remain
usable. Exposing these source routes alone does not activate schema15 or qualify
an installed native/rootless provider.

The action is `validate`, `realize`, `initialize` or `unmount`. With
`provider_operations_available: true`, take both versions from the current
target detail. This body requests a check of an existing mount for a target
at resource version 2 and spec version 1.

```json
{"expected_version": 2, "expected_spec_version": 1, "action": "validate"}
```

Use `realize` to establish and then validate an approved managed mount. For either
action, submit `Idempotency-Key` with the request. Follow `Location` to observe the
operation and read the target detail for observed health and its timestamp.
Read `GET /api/v3/storage-targets/{target_id}/spec-identity` to obtain the five
fields for an initialization request. The operator separately confirms the
new empty-owned root. Initialization alone requires the full target/spec/digest/archive UUID
confirmation in the
[provider submission contract](schemas.md#storage-authority-and-placement-resources).
Unknown fields, client policy bodies, host paths and commands refuse. Unmount
requires a disabled and drained target; it cannot unmount the original archive.
Native unmount admission requires current readiness for that action from the
protected provider. General provider availability alone does not establish
unmount readiness. Without it, the action refuses503/HFAPI023.
The response uses `ReadResponse`; its data is the schema1 provider operation
observation, including the exact target/spec/provider-policy/product-policy
versions, publication mode and lifecycle. It never returns private policy bodies,
host paths or native proof contents. Running and uncertain are nonterminal.

On the same writable, selected SQL owner with a qualified provider lane, a
config-write caller can replay its key after readiness expires or new admissions
close. The same target and body return the original operation's current
observation and `Location`. Changing the target or body with that key returns
409. Only a fresh key requires current readiness for the requested action and
checks the current target versions and policies. Other principals have separate
key scopes. A successful
admission does not report Ready: only observed storage checks plus independently
stopped/fenced execution can support its later terminal result. A lost HTTP reply
or timeout never cancels the accepted work.

### Target-aware durable job requests

These routes use the selected database storage profile. Each Sync or Plan
resolves one destination from its saved Library versions. Verify identifies
one target and publication. An accepted key can still be read after an
executor goes offline or a target begins draining. Fresh work requires a
capable worker for that command. The existing authentication, idempotency,
request bounds and event retention rules apply.

| Method/path | Authorization | Request/result |
| --- | --- | --- |
| POST `/api/v3/jobs/syncs` | write | Schema2/jobs-v2 selectors with optional exact read set, durable target-aware acceptance |
| POST `/api/v3/jobs/plans` | read | Schema2/jobs-v2 selectors with optional exact read set, frozen plan scope |
| POST `/api/v3/jobs/verifications` | write | Schema2/jobs-v2, mode revision, target ID, immutable revision selector and publication ID |
| GET `/api/v3/jobs` | read | Bounded cumulative job headers, optional limit/after job ID |
| GET `/api/v3/jobs/lookup` | read | Principal-scoped lookup using the original Idempotency-Key |
| GET `/api/v3/jobs/{job_id}` | read | Accepted intent in its original format, current state and normalized items |
| GET `/api/v3/jobs/{job_id}/history` | read | Retained events and terminal summary |
| POST `/api/v3/jobs/cancellations` | write | Schema1/jobs-v1 and job_id, keyed cancellation |
| GET `/api/v3/jobs/cancellations/keys` | read | Principal-scoped cancellation lookup |
| POST `/api/v3/jobs/retries` | write | Schema1/jobs-v1 and source_job_id, failed-item child with original target/spec and SHA pins |
| GET `/api/v3/jobs/retries/keys` | read | Principal-scoped retry lookup |
| GET `/api/v3/jobs/{job_id}/progress` | read | Scoped archive UUID, progress and event position |
| GET `/api/v3/jobs/{job_id}/events` | read | Bounded retained event page |
| GET `/api/v3/jobs/{job_id}/events/stream` | read | Finite event stream with durable job-scoped cursors |
| GET `/api/v3/jobs/{job_id}/result` | read | Original committed envelope with its admitted archive UUID |
| GET `/api/v3/jobs/{job_id}/outcome` | read | Aggregate item and attempt provenance |
| GET `/api/v3/jobs/{job_id}/attempts/{attempt_id}/result` | read | Exact original envelope for the selected attempt |

A v3 acceptance identifies both the original compatibility archive and the
archive receiving this job. Its `storage` object contains the immutable
target, spec version and digest. Single-job responses link to the storage
resource with `rel="storage-scope"`. From a list entry use
`/api/v3/jobs/{job_id}/storage`. For a job admitted with `jobs-v2`, use
v3 for all subsequent reads and actions. V2 lists contain legacy jobs only.

To sync a saved Library entry, send the following JSON to
`POST /api/v3/jobs/syncs` with an `Idempotency-Key`. Substitute the saved
repository selector. The server resolves its destination and returns the
accepted job URL in `Location`.

```json
{
  "schema_version": 2,
  "namespace": "jobs-v2",
  "selectors": ["model:example-org/example-model"]
}
```

For Sync or Plan against a specifically reviewed saved version, add these five
preconditions to the same request. `expected_entries` must include each
selected repository exactly once, with its saved Library version. The four
storage fields come from the [spec identity read](#target-resources) for its
saved destination.

```json
{
  "expected_entries": [{"selector": "model:example-org/example-model", "version": 3}],
  "expected_target_id": "default",
  "expected_archive_id": "2ca0c2ab-4665-4afa-ad02-bc8591f92a0d",
  "expected_spec_version": 2,
  "expected_spec_digest": "abababababababababababababababababababababababababababababababab"
}
```

Fresh admission compares the supplied read set with the Library versions and
storage specification in the sealed job. A stale read set refuses with 409.
The original key and body still observe an accepted job after the saved
destination or available executor changes.

### Desired Library destination

| Method/path | Request/result |
| --- | --- |
| GET `/api/v3/library/entries` | Bounded placement-aware page; optional `limit`1..100 and `after` repository selector |
| GET `/api/v3/library/entry?type=model&id=org/model` | One saved repository identity with desired destination and actual placements |
| POST `/api/v3/library/entries/save` | `expected_version`, complete `repository`, `desired_target_id`, `expected_target_version` |
| POST `/api/v3/library/entries/remove` | `expected_version`, `repository_type`, `repository_id`; retain a versioned tombstone and placement history |
| GET `/api/v3/jobs/{job_id}/storage` | Exact sealed target/spec digest and provenance, without private host paths or policy bodies |

Create uses Library `expected_version=0`; edits use the current entry version.
The target version guards the selected enabled destination. Save commits the
new immutable Library version and desired target together. Actual placements
remain separate observations carrying target/archive identity, exact SHA and
publication ID, manifest digest, membership, observation time and availability.
Changing desired A to B preserves every actual A copy and its locator; it neither
moves bytes nor invents a B publication. The repository remains one identity.

Strict old Library bodies cannot represent nonoriginal desired placement. Legacy
read/export/edit paths that would omit or reset that intent refuse409;
clients must use the new resource contract. Legacy operations remain pinned to
the original target rather than following a changed default. Existing-key job
observation occurs before fresh placement capture: a matching original accepted
request still returns its original job after a destination change. Its immutable
intent JSON/digest and sealed target/spec scope remain unchanged. Fresh
legacy requests with a nonoriginal destination refuse with 422. A v3 job
selection spanning multiple saved targets conflicts with 409. The browser uses
v3 Library resources when the negotiated storage profile advertises
`library_destinations_available`. Target-aware Sync and Plan also require
`target_aware_execution_available`. See the [Library workflow](web-ui/library.md#understand-destination-and-actual-copies).

## Target-qualified indexed metadata

With the database storage-target profile enabled, authenticate and request
`GET /api/v3/reads/profile`. This schema-3 profile pins the controller and
original archive UUID before collection. A qualified read uses the indexed read
route suffix under `/api/v3/reads`. Its wrapper contains `observation`,
`publication`, `request_id`, the existing command `envelope` and
`next_cursor`. The observation names every selected target and its own observed
generation, freshness and coverage. A target may retain usable last-known data
while unavailable. A target with no usable generation reports incomplete coverage.

Use the query parameter `target_id` for observed placement. Inventory, Library,
catalog search, detail and facets also accept `desired_target_id` for configured
intent. Exact reference, manifest, file/dependency page, card, variants, report,
health and estimate requests require one `target_id`. An exact catalog-detail
SHA and publication pair also requires a target. The `runs/{run_id}` query
accepts `report_type=verification` to require verification evidence. Qualified
publication locators identify the target and the logical published export by
archive UUID. Both paths are relative to that export. Existing v1 and v2 reads
stay pinned to the adopted original archive. Metadata access covers the whole
Library. The consumer needs its own grant on the selected read-only export.
