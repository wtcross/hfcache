# REST client reference

Use the same synchronous client library for REST readers and writers. Reader
hosts need only the base wheel, endpoint and separate protected API credential;
they need no archive mount/TOML, service UID, Hub credential or server/MCP extra.
No API failure falls back to local archive execution or starts a daemon.

The optional [MCP example](mcp.md) uses its own SDK, MCP-reader bearer and `/mcp/`
endpoint. REST, MCP and Hub credentials are separate and never forwarded between
interfaces. [REST routes and effects](api.md#routes-and-effects) define current
capabilities; [CLI output](cli.md) defines terminal and admission rendering.

## Endpoint and credential selection

Client TOML is a separate strict schema-1 domain, with no archive storage, Hub
credential or server-listener fields. Explicit CLI `--api-url` and `--api-socket`
are mutually exclusive and override the configured endpoint as a group: choosing
one clears the other. Without a CLI endpoint use the configured URL/socket, then
the local Unix-socket default `/run/hfcache/api.sock`.
`resolve_client_config(path=None, ...)` uses optional installed
`/etc/hfcache/client.toml`: a missing default permits defaults, while an explicit
missing file or an installed unusable/malformed file fails HFAPI017. It reads no
archive TOML. Operational commands resolve these settings only when invoked;
local help/version and explicit local validation do not construct an API client.

API credential precedence is explicit `--api-token-file`, then configured token
file, then explicitly named systemd API credential. Resolve only the selected
source; a selected missing/unsafe/malformed source is an error, never anonymous
fallback. No plaintext-token option, Hub token reuse, ambient discovery or browser
credential handling is provided. Exact values register for shared redaction before
use and never appear in diagnostics or fingerprints.

## Client configuration and setup

[`ClientConfig`](../src/hfcache/client_config.py) requires explicit integer
`schema_version=1`; unknown fields and coercion are refused. It is independent of `ApplicationConfig`. Optional
`api_url` and `api_socket` are mutually exclusive; optional `api_token_file`,
`ca_file` and canonical UUID `expected_archive_id` are separate reader settings.
`credential_name` defaults to `hfcache.api`, resolved only through the explicitly
named systemd credential directory when no token file wins. Names use
`[A-Za-z0-9._-]{1,128}`, excluding `.` and `..`. The settings file is a nonempty
regular UTF-8 TOML file of at most 1 MiB; final symlinks, unstable descriptor
metadata, unreadable files and malformed TOML fail safely without input echo.
Protected token loading separately checks every path component/inode as documented
by the [server credential contract](server.md#credentials-and-capabilities).
A missing/unsafe selected credential retains HFAPI003 / exit 10.

`read_profile` defaults to `"legacy"`. Select `"indexed"` to read the
adopted archive's indexed metadata, or `"target-qualified"` to read across
storage targets. The qualified profile accepts optional `target_id` and
`desired_target_id` settings. [Read multiple storage targets](#read-multiple-storage-targets)

| Setting | Default | Range / purpose |
| --- | --- | --- |
| `connect_timeout` | `5.0` seconds | Finite `(0, 300]`; connect/pool budget |
| `read_timeout` | `30.0` seconds | Finite `(0, 3600]`; read/write budget |
| `read_retries` | `2` | Integer `0`–`5`; read retries only, no automatic POST replay |
| `poll_interval` | `0.2` seconds | Finite `(0, 60]`; operation observation interval |
| `wait_timeout` | `300.0` seconds | Finite `(0, 86400]`; observation deadline, never cancellation |
| `max_response_bytes` | `16777216` | Integer `1024`–`67108864`; actual per-response bytes |
| `max_pages` | `10000` | Integer `1`–`10000`; page-walk continuation ceiling |

All client paths must be absolute and refuse dot/traversal, backslash and control
components. URLs allow only a safe optional root prefix with ASCII alphanumeric,
underscore or hyphen components. HTTPS is required except `localhost`/numeric
loopback HTTP; userinfo, query, fragment and backslash are refused. After its
selected token is resolved/registered, the client also refuses a configured URL
containing that bearer, including a superficially safe path prefix.

[`packaging/client.example.toml`](../packaging/client.example.toml) is a complete
reader example with endpoint/source-path placeholders, independently versioned
from archive/server TOML. Copy only after choosing the intended API authority and
separately provisioning its protected credential. Default named `hfcache.api` is
API-only and never a Hub credential.

A reader setup uses only client configuration and a separately provisioned
protected API reader credential. For example:

```toml
schema_version = 1
api_url = "https://archive.example.com/management"
api_token_file = "/etc/hfcache/api-reader.token"
# ca_file = "/etc/hfcache/archive-ca.pem"
# expected_archive_id = "01234567-89ab-4cde-8fab-0123456789ab"
```

A local reader can use `api_socket = "/run/hfcache/api.sock"` instead of `api_url`,
while still authenticating. A writer uses the same client with its distinct
protected writer API source; it gains no authority to bypass server/domain gates.
The base wheel supplies HTTPX/client support without the `server` extra. Never
put a literal bearer in TOML or URL. These setup examples do not start a listener,
change installed writer configuration or perform archive operations.

### Select indexed metadata reads

Use `read_profile = "indexed"` in client TOML, or select it for one invocation.

```bash
hfcache --client-config /etc/hfcache/client.toml --read-profile indexed status
hfcache --client-config /etc/hfcache/client.toml --read-profile indexed --json list
```

The authenticated `/api/v2/read-profile` handshake pins the controller, archive
and target before reading indexed metadata. Unknown or mixed wrappers refuse.
Each page declares its generation, freshness, coverage and observation times.
Complete page walks retain that identity and refuse a generation change. Restart
from the first page after an obsolete-continuation response. No negotiation
failure selects another profile or accesses a local archive.

Indexed metadata `--json` output retains the schema-2 observation wrapper.
Human output includes its freshness and coverage. `runs show` reconstructs the
complete bounded report from pages pinned to the original source name, digest,
header and generation, then validates its durable report schema. Its JSON
envelope retains the existing full-report data shape inside the observation
wrapper. Commands, configuration,
operation receipts and original-operation observers continue using their
existing v1 endpoints. Explicit live diagnostics retain their own contracts.
The legacy profile selects the existing v1 metadata routes. Server restart
selection and rollback are described in the read-index operations guide.
[Indexed API contract](api.md#indexed-read-profile),
[read-index operations](database-operations.md).

## Transport and compatibility

API URLs require HTTPS except explicit loopback HTTP; optional normalized root
prefixes identify the configured proxy mount. Off-host access requires verified
TLS using default trust or an explicit CA file.
Unix sockets still authenticate. Refuse URL userinfo, token/query fragments and
endpoint escape; disable redirects and ambient proxies/netrc/credentials. Response
links cannot redirect Authorization to another authority. Bounded streamed reads
validate actual bytes, strict JSON/version/Envelope shape and identity before use;
malformed/truncated/oversized responses never become partial success. Response
headers are bounded to 32 KiB; accept one JSON media type with optional UTF-8,
identity/no encoding, consistent bounded Content-Length and maximum JSON depth 32.
Encoded request bodies also obey `max_response_bytes` and depth/finite-value
validation before transmission; these client ceilings never override the server's
possibly smaller request limit.

Unix connections use a narrow public HTTPX/HTTPCore adapter that closes owned
sockets on failed connects and response cleanup; no IP fallback is permitted.
TCP/TLS continues through HTTPX. HTTPCore is an explicit base dependency at the
already-locked 1.0.9 version; [decision 119](adr/decision-119.md#context-decision-and-rationale)
records the observed missing-socket leak and supported-interface rationale.
[`unix_http`](../src/hfcache/unix_http.py) owns descriptor creation/connect and
stream cleanup; [failure-path tests](../tests/unit/test_unix_http.py) retain
exception tracebacks while checking that failures release descriptors.
Zero-length writes perform no socket I/O, matching the locked backend contract.
An empty HTTP end-of-message write must not close a connection before its already
received response can be read. Actual nonempty I/O failures retain owned cleanup;
no retry, replay or classification shortcut is introduced.

Negotiate API/envelope compatibility and needed capabilities explicitly. Preserve
request IDs as request correlation, operation IDs as admission identity and domain
run IDs as report/result evidence. An old operation retains its admitted archive
UUID/fingerprint after policy changes. Paginated reconstruction retains the first
Envelope's invocation metadata and named-array ordering; stale cursors/changed
scope are visible refusals. Finite per-response bytes, page count, timeouts and
read/poll retry budgets prevent endless observation without silent truncation.

## Submission and observation

Generate or accept one nonsecret key before the first POST. A keyed 202 is durable
admission only; poll authenticated status/events and retrieve the exact terminal
Envelope. Keep its domain exit/error/partial-result classification even at HTTP 200.
No client request cancels accepted work. Once POST transmission begins, a lost,
truncated, malformed or identity-inconsistent acknowledgement (including an unsafe
202 or untrusted error body) is HFAPI020 with the original key/route: admission
may already exist. A validated remote problem retains its server code/exit and
original key/route on `RemoteApiError`, including a generated key. Even a valid
HFAPI008/500 may follow durable admission and is not proof of nonexecution.
Pre-send validation remains a config/protocol refusal. Missing/expired history or an
observation timeout preserves uncertainty and the original key/ID;
never generate a new key to replay uncertain mutation. Authenticated key lookup
observes without submitting and remains within the credential-class namespace
and, for Basic, the same stable administrator subject. A legacy bearer
key is not a current Basic key. Ordinary ID observation does not establish
ownership of the operation's key or original creator.

The central client errors are HFAPI017 configuration and HFAPI018 protocol/
compatibility at exit 10; HFAPI019 connectivity and HFAPI020 uncertain submission
at exit 20. Auth/capability problems retain their existing API codes; exact terminal
domain Envelopes retain their own application exits. Diagnostics never echo raw
response bodies, bearer values or transport exception text.

## Typed synchronous interface

`ApiClient(config, *, transport=None, sleep=..., monotonic=...)` owns and closes
its HTTP client, including through a context manager. Construction makes no hidden
request; explicit `capabilities()` / `require_capabilities()` negotiate compatibility.
Trusted transport/clock injection supports hermetic tests, not a remote option.

The interface provides `read(path, params=...)`, `iter_pages(path, field, ...)`,
`submit(path, body, key=None, on_key=...)`, `lookup(key)`, `operation(id)`, `events(id, after=0, limit=None)`,
`result(id)` and `poll(id, ...)`, plus `version()`, `health()` and
`validate_installed()`, `validate_candidate(content)` and
`plan_candidate(content, selectors=(), key=None, on_key=None)`. Submission returns its retained key alongside
the typed acceptance; an unusable post-transmission acknowledgement raises
HFAPI020 with original key/route instead of replaying. `on_key` exposes the generated/explicit key before the HTTP send so callers
can preserve a lookup handle even if acknowledgement is lost. The CLI prints
that validated handle before sending, even in quiet mode. The
selected credential is loaded once per client object; construct a new client
after deliberately changing its source/value rather than discovering replacements
or borrowing another credential during a request.

Public paths are complete `/api/v1/...` paths. The client prepends its configured
URL root prefix and checks returned status/result/events links against the exact
derived same-operation paths; it never follows arbitrary server links or redirects.
`iter_pages(path, field, params=None)` yields typed `ClientRead` pages, pins archive
UUID/fingerprint/command and refuses cursor cycles, duplicate primary row identities
and max-page exhaustion. SHA-256 identity digests use a cumulative digest-byte
ceiling of `max_response_bytes`, without aggregating result rows. Per-page request/
domain observation IDs may legitimately differ; the CLI adapter reconstructs
complete data and keeps the first Envelope's invocation metadata. A valid failed
domain Envelope is yielded intact and terminates the walk, even when its failure
data lacks the requested array; its exit must not become a generic protocol error.
Exact nonpage responses reject a nonnull wrapper `next_cursor`.

Run reports use the narrower helpers in
[`client_runs`](../src/hfcache/client_runs.py): `read_runs_page(client, limit=None,
cursor=None)` returns one `ClientRead` page, and `read_run_report(client, run_id)`
returns one exact report. They negotiate read capability, enforce existing byte
bounds and archive identity, and preserve a valid failed server Envelope without
requiring success-only payload fields. Inventory contains unique 32-character
lowercase hexadecimal run IDs. Detail binds the requested ID, Envelope ID and durable report ID/archive,
using the existing run, recovery or verification report model. A historical
report's policy fingerprint may differ from the current response fingerprint.
These helpers never open a client archive, writer policy or report filename.

`runs list [--limit N] [--cursor TOKEN]` requests one page, with a default limit of
min(100, authenticated server page limit), an explicit range of 1–10,000 and the
server's smaller cap. It never collects all pages or restarts a stale cursor.
`runs show [--] RUN_ID` accepts only an exact 32-character lowercase hexadecimal
domain run ID.
Candidate/archive configuration, job flags and local modes are refused before
settings or credential access. Ordinary file-based management-client setup
remains supported.

Each successful read prints the original server Envelope on JSON stdout and one
compact stderr line before it, including in quiet mode: `Run read metadata: `
followed by exact fields `schema_version=1`, `command` (`runs` or `runs read`),
`run_id`, `request_id`, `archive_id`, `config_fingerprint`, `next_cursor`.
The complete line is at most 2 KiB, has nonnull archive/policy identities and only a
bounded safe opaque cursor; detail has a null cursor. Unsafe or secret-bearing
metadata is refused rather than redacted into a new identity. Failed reads need
no success notice. This metadata is read correlation and pagination evidence,
not an operation receipt or domain outcome.

`operation_response(id)` / `lookup_response(key)` return validated
`ClientRead` with the exact server metadata Envelope; the existing operation/
lookup conveniences still return its typed receipt. `observe(id, timeout=...,
on_event=..., after=0)` observes exact result and optional sanitized bounded event
pages under one absolute deadline. Existing `poll` remains compatible without
mandatory event fetching. CLI helpers `submit_job`, `observe_operation` and
`admission_payload` separate typed terminal output from explicit detach and retain
already validated handles on classified errors.

Standalone `result(id)` and `events(id)` fetch exact operation metadata if it is
not already known. Result UUID/fingerprint/domain run ID and success/failure must
agree with that receipt; cached immutable identities cannot be replaced by current
policy. Event pages likewise retain admitted identity and require contiguous
sequences or the explicit `oldest_sequence`/`truncated` gap.
An omitted event limit is adaptive: no `limit` query parameter is sent, so the
existing route selects min(100, configured max_page_size, operation_max_events).
Explicit integer limits retain their existing validation/meaning. Progress
observation drains contiguous retained event pages through a final empty page
before treating that batch as exhausted; the empty response also counts against
that drain's max_pages. All observation reads, including empty drain/status/
result requests, share the existing absolute deadline and finite retry/body budgets. No extra
capability request is needed, and a terminal result never justifies silently
skipping retained progress. Existing poll without events remains compatible.
Polling checks its absolute deadline between retries and on each transport chunk; arriving bytes
never reset that deadline. Read retries cover transport failures
only; malformed responses or validated remote problems do not trigger replay.

For library use after separately provisioning the configured API source:

<!-- executable-example: reader-version -->
```python
from hfcache.client import ApiClient
from hfcache.client_config import resolve_client_config

with ApiClient(resolve_client_config()) as client:
    client.require_capabilities("reads")
    response = client.version()
    envelope = response.envelope
```

Construction loads settings/credentials but sends no request; the explicit
negotiation and version calls above contact only the configured management API.
The client has no artifact-byte transfer or local archive reader.

### Observe a sizing request after an uncertain acknowledgement

For an authorized installed-policy sizing request, save a unique nonsecret key
before sending. Replace the illustrative `original_key` below with that saved
key. This example makes one POST, which contacts the Hub and writes an operation
receipt; it preserves archive content. Run it once for the intended request.
After a lost acknowledgement, its only next step is authenticated lookup of the
same key, followed by finite observation of that original operation.

<!-- executable-example: uncertain-sizing -->
```python
from hfcache.client import ApiClient
from hfcache.client_config import resolve_client_config
from hfcache.client_errors import UncertainSubmission

original_key = "replace-with-your-saved-sizing-key"
with ApiClient(resolve_client_config()) as client:
    client.require_capabilities("read", "operations", "operation_history")
    try:
        submission = client.submit("/api/v1/plans", {"selectors": []}, key=original_key)
    except UncertainSubmission as error:
        operation = client.lookup(error.key)
    else:
        operation = submission.acceptance.operation
    operation_id = operation.operation_id
    envelope = client.poll(operation_id, timeout=30).envelope
```

Inspect `envelope.exit_code`, warnings and errors to interpret the sizing result.
An observation timeout or failed lookup leaves the saved key and any known
operation ID as recovery handles; it does not prove nonexecution. Do not rerun
this submission block to recover. Use the read-only `operations lookup/show/wait`
commands in [reconnect after lost acknowledgement](api.md#reconnect-after-lost-acknowledgement).
Missing/expired or interrupted history remains uncertain and needs
[recovery review](recovery.md#preserve-four-kinds-of-authority), never a new-key
submission. The same rule applies to mutating jobs.

The CLI uses these primitives for operational CLI modes and explicit resumable
observation. The independent [consumer helper](consumers.md) still owns bulk
copy and complete local verification against exact publication identity.

## CLI dispatch

Terminal JSON rendering preserves a valid original Envelope before human-output
formatting inspects optional command payloads. Failed read payloads need no
success-only fields; human diagnostics retain only structurally valid partial
check rows, with registered credential redaction. Partial results are
informational and never submission authority. Diagnostics identify the effective
authenticated client profile and endpoint; native defaults and local executables
do not describe a selected rootless client overlay.

The modes below report writer truth through the API. Reader setup needs
only this client configuration/credential, not `/etc/hfcache/config.toml`, archive
mount, service UID or Hub credential. Connection failure is a transport error;
there is no local archive fallback or automatic daemon start.

| CLI mode | Current boundary |
| --- | --- |
| help; `version` | Local, configuration/server independent |
| `version --server` | Authenticated server version, exact server Envelope |
| `client describe` | Narrow selected-authority metadata from authenticated capabilities/version reads; no new API route or submission |
| `status [selectors]` | API pages reconstructed completely |
| `list [selectors] [--type] [--revisions]` | API inventory plus exact revision rows when requested; consistent join or visible refusal |
| `runs list [--limit N] [--cursor TOKEN]` | One exact authenticated inventory page and bounded separate read metadata |
| `runs show [--] RUN_ID` | Exact authenticated durable report, with requested/run/archive identity checks |
| `search`, `tags` | Catalog search/facets, completely collected within bounded pages |
| `catalog show`, `catalog variants` | Catalog detail and exact-publication technical observations |
| `catalog refresh` | Writer-only keyed offline supplemental capture; no Hub request or integrity verification |
| `archive init --inspect` | Configured writer inspection, no required client root; optional root only checks returned authority |
| `verify --estimate` | API metadata; no client hashing/probes |
| `config validate` | Installed writer policy/source validation through API |
| `--config PATH config validate` | Writer-only bounded local candidate content; syntax/policy validity separate from compatibility |
| `config validate --local` | Explicit local/bootstrap validation, never automatic fallback |
| `plan [selectors]`; `--config PATH plan [selectors]` | Keyed installed reader / candidate writer job, then exact terminal Envelope |
| `doctor --read-only` | Keyed reader diagnostic job; installed Hub checks, no write probes |
| `serve` | Writer-local foreground bootstrap |
| sync, actual verification, probing doctor, maintenance/confirmed init | Typed keyed API jobs with exact terminal results by default; explicit writer capability/guards for effects |
| `operations show`, `operations lookup` | Exact authenticated server metadata Envelopes; no submission |
| `operations wait` | Bounded sequenced progress then exact terminal command Envelope, or retained-handle observer refusal |
| Explicit `--detach` | Identified admission object after validated 202, separate from terminal Envelope |

Remote JSON rendering preserves the complete server Envelope command/run ID,
started/finished timestamps, status/warnings/errors, exit and payload; client
request/observer IDs never replace domain evidence. Joined/paged data retains the
first appropriate server Envelope's invocation metadata. Human output keeps the
same supported shapes and warning behavior. A 202 receipt is never rendered as
a completed result; plan/read-only diagnostics await their terminal Envelope.

`client describe` creates its own successful standard Envelope with command
`client describe`, metadata schema version 1, a 64-hex profile fingerprint,
canonical endpoint, authenticated REST credential class, validated archive UUID
or null, API instance ID, and a 64-hex `authority_fingerprint`. Its only requests
are existing `GET /capabilities`
and `GET /version`. A nonzero response Envelope remains the original server
Envelope. Protocol/authentication/transport failures retain existing codes.
The profile fingerprint hashes canonical allowlisted resolved authority settings:
endpoint, selected absolute settings path, expected archive UUID, credential
class, selected CA-file path and metadata schema version. It excludes bearer/Hub
tokens, token paths/names, whole settings, timing and workload options. The JSON
does not expose settings/CA paths. Canonical endpoint representation retains the
supported verified HTTPS or loopback HTTP URL, or `unix:` plus the selected
absolute socket. It adds no routing selector. Unknown archive identity stays
null. A host-integrated registry must additionally bind its fixed launcher and
target host; this client does not discover host/container deployment identity.

`authority_fingerprint` hashes canonical sorted compact JSON of metadata schema
version, profile fingerprint, endpoint, REST credential class and archive UUID.
It omits instance ID to permit observation after a restart of the same known
archive. The compare-only global `--expected-client-scope SHA256` is optional for
keyed jobs, remote installed/candidate configuration validation, and operations
lookup/show/wait. It revalidates the actual resolved
metadata in that target invocation's same API client before a POST or any handle
lookup/wait request. Mismatch or an unknown archive UUID refuses with `HFAPI017`;
failed metadata Envelopes remain exact. It grants no authority or routing and
never triggers replay or cancellation. Other commands reject it before opening
settings/credentials. Local configuration validation still rejects the pin;
remote validation gains no idempotency key, receipt or execution lane. Lookup/show
still reject explicit wait-timeout options.

The CLI's aggregate result is finite too: accumulated rows must fit the
configured response budget or fail visibly. It never silently truncates inventory.
`list --revisions` combines base inventory and revision pages, preserving base
empty/unmanaged rows and checking archive/fingerprint, row membership/counts,
current revision/publication identity and uniqueness. Changed/inconsistent evidence
is a refusal rather than mixed publication metadata. Pages are still not an
archive-wide snapshot.

An explicit global `--config` is candidate content only for validate/plan, even
when equal to the legacy default path. Other API modes reject it, and
all API modes reject Hub `--token-file`; use `--client-config` / API credentials.
Local validation explicitly selects `--local`. Candidate file content is bounded
independently of the server JSON cap; escaping/wrapper overhead can produce 413.
A valid incompatible candidate remains valid but cannot plan through changed
root/UUID/endpoint/credential authority. If installed policy is broken, syntax
validation can still succeed with unknown compatibility. Neither result installs
policy or grants mutation authority.

Representative reader invocations, after separately provisioning the API:

```text
hfcache --client-config /etc/hfcache/client.toml --json status
hfcache --client-config /etc/hfcache/client.toml list --revisions --type model
hfcache --client-config /etc/hfcache/client.toml version --server
hfcache --client-config /etc/hfcache/client.toml archive init --inspect
```

Candidate validate/plan requires the writer API source; `--config` names a file on
the CLI host, never a server file to open. Installation/backups remain privileged host work. Browser code never receives
the API bearer. See [candidate authority](configuration.md) and the client
integration/profile guidance below.

## Submit, detach and resume

All operational modes use the API without a direct local mutation backend.
Archive root/UUID, Hub credentials, preflight, common flock, scope/recovery proof
and private verification stay server-owned. Explicit local validation, help/local
version and foreground serve remain named bootstrap boundaries; unavailable API
never activates local execution. Pure request objects do not import executors.

Job commands wait by default and render the exact terminal server Envelope once,
including nonzero domain exits and partial results. This also applies to semantic
read jobs such as planning, read-only diagnostics and maintenance previews.
Global `--idempotency-key KEY` deliberately reuses an existing valid key for an
identical route/body. Otherwise generate one before POST. Print the validated
key to stderr before transmission and accepted operation ID before waiting,
including quiet mode; these nonsecret handles survive an acknowledgement loss.

Explicit global `--detach` renders admission separately. JSON output is exactly
`schema_version=1`, `kind="operation_admission"`, `idempotency_key` and
`acceptance` containing the validated server acceptance. There is no fabricated
terminal `outcome` or `exit_code`. Successful detach means accepted, not executed
or completed; human output says so too. Default commands never replace their
terminal Envelope with this object.

`operations show ID` and `operations lookup -- '<original-key>'` preserve exact server metadata
Envelopes (`operations show` / `operations lookup`) with `data.operation`.
`operations wait [--after N] -- '<operation-id>'` observes without submitting. The cursor resumes
sanitized bounded event pages; explicit oldest-sequence/truncated metadata reports
retention gaps. Ordinary progress requires both streams to be terminals with quiet off.
Gap notices, warnings/errors and mandatory safety handles remain on stderr even
with quiet and JSON.
No raw logs or event fields can become executable input or stdout JSON fragments.
The CLI escapes nonprintable Unicode/control characters in event text, keeping
each event one plain stderr line.

`--wait-timeout SECONDS` overrides client `wait_timeout` for job observation or
operation waiting, with finite `(0, 86400]` seconds. One absolute observation
deadline covers status/event/result reads and retries; trickling bytes/progress
cannot renew it. HTTP connect/read budgets and server queue/lock budgets remain
distinct. Job-only flags on non-submitting reads/bootstrap are refused;
operation wait accepts timeout/cursor, while show/lookup do not submit.

Timeout or Ctrl-C during observation yields HFAPI019 / exit 20 with original known key/operation ID/
route and a statement that accepted work may continue. Lost/unusable POST
acknowledgement, including interruption before it can be established, remains
HFAPI020. Other valid server/transport/protocol errors keep
their taxonomy plus known handles. A local observer error is not a terminal
execution Envelope. Never cancel accepted work or automatically replay with a
new key; missing/expired HFAPI013 or interrupted HFAPI015 history remains uncertain.
Validated retained-key 5xx refusals explicitly warn that work may continue while
preserving their server taxonomy; they are not proof of nonexecution.

Initialization requires the user-restated root. Its legacy optional UUID is
obtained from authenticated configured-target inspection when omitted, and must
match if supplied. No-confirm initialization performs no POST: preserve a failed
inspection Envelope, or return local HFARG003/HFMNT014 refusal with successful
unchanged inspection data plus `configured_archive_id` / `config_fingerprint`
and local invocation metadata. Disabled writer initialization explicitly refuses
HFAPI002 before POST; generic missing negotiated capabilities remain HFAPI018.
Confirmed submission still requires strict server DTO/maintenance guards. Existing production
archives must not be initialized again.

For a separately provisioned writer API source, these examples illustrate the
interface; run only against a separately authorized scope:

```text
hfcache --client-config /etc/hfcache/client.toml --json --detach sync
hfcache --client-config /etc/hfcache/client.toml --json operations lookup -- '<original-key>'
hfcache --client-config /etc/hfcache/client.toml --json operations show <operation-id>
hfcache --client-config /etc/hfcache/client.toml --json --wait-timeout 300 operations wait --after 12 -- '<operation-id>'
```

Use the same configured authority and credential class for key lookup, including
the same stable subject for Basic. A stopped
client or sync/verify client service stops observation, not the server executor;
use [server drain](server.md#restart-and-drain) and
[recovery](recovery.md#preserve-four-kinds-of-authority) for execution
ownership. [Decision 120](adr/decision-120.md) records this boundary. Scheduled clients use the profile-specific boundaries below.

### Browser observation sessions

The [browser recovery guide](web-ui/operations.md) describes the independent
route-independent controller and bounded32-record/64KiB session registry. It
stores safe handles, not credentials or request/result bodies; restored terminal
summaries remain unverified. A legacy bearer-key reference stays separate from
the current Basic namespace. There is no automatic POST retry, cleanup or
operation cancellation.

Browser session observation has its own lower limits:8MiB per read response
clamped to the route ceiling, shared32MiB encoded retained evidence, two global
reads/one per handle, three eligible GET retries after the initial attempt at
1/2/4seconds,120cycles/five minutes, and32events/64KiB per handle. These do not
alter the Python client's configured wait budget or server operation retention.
Explicit compatible reconnect refreshes authenticated read context while
retaining original operation scope; an API instance change is not a new
submission. Typed query handles survive route changes only within one authenticated
session. Reconnect permanently clears and retires those handles; feature controllers
create replacements against the current client, and an old handle cannot fetch again.
Stop observing only aborts local observation.

## Native Unix and public prefixes

Native Unix keeps fixed unprefixed local API paths usable
even when the same server has a public TCP `root_path`. Only trusted supported
Unix transport scope (`client=None` plus absolute Unix-path/None-port `server`)
selects that behavior; a missing peer alone is insufficient. Authentication/Host/Origin/bounds
remain. Returned links use the request's effective prefix, while TCP clients keep
their configured URL prefix and strict link checks. No new client setting or
schema is added; see [decision 123](adr/decision-123.md). Native Unix also accepts
the configured-prefixed spelling and emits matching operation/docs links; its
unprefixed OpenAPI view uses `/` without mutating the public cached schema.

## Fixed rootless client integration

The guarded rootless profile uses `/usr/local/libexec/hfcache-client`, which
launches the API-only image client through fixed local Podman and a file-mounted
REST credential. It uses no host `ImportCredential`. API/worker sockets and user
manager selection remain fixed by the indexed release. No bearer reaches browser
code, argv or ambient environment, and no generic executable or bare-host fallback
is exposed. Preserve the independent host guard, read-only archive and writer
masks. See [container profiles](containers.md#bind-selection-to-actual-execution).

Client stop, page closure and uncertain acknowledgements never cancel accepted
work or authorize replay. Retain original keys/IDs and use explicit original
observation. [Managed configuration](web-ui/configuration-and-tags.md) separately
requires exact-base assessment, a matching successful preview, guarded Apply and
original private-outcome observation.

## Scheduled service observation

The guarded rootless deployment does not enable legacy calendars. In the
supported native scheduling profile, ordinary CLI waits remain finite and the
packaged sync/verify oneshots use
[`scheduled_client`](../src/hfcache/scheduled_client.py) for only fixed `sync` or
`verify-full`, keeping the unit active across repeated finite windows until the
exact terminal Envelope/exit is observed. Later timer ticks therefore merge into
the active service rather than creating duplicate submissions. No request queue,
domain engine, automatic POST replay or application scheduler is added.

[`scheduled-client.example.toml`](../packaging/scheduled-client.example.toml)
selects local Unix socket, API-only named `hfcache.api` credential and an explicit
expected archive UUID; replace its placeholder before enabling scheduling.
The same credential name is used by daemon/clients for encrypted-name binding,
separate from daemon-only Hub `hf-token`. Clients use AF_UNIX and need no archive
access; actual verifier imports no credential and has independent no-IP/source
masking. Host enforcement remains deployment acceptance.

The private [schema-1 handle](schemas.md)
binds fixed command, canonical endpoint, expected UUID and REST-writer class to
one key and optional accepted ID. Fsync key before the sole POST. Any existing
handle, including a crash before POST, permits only lookup/observation. Unknown/
malformed/future/mismatched history stays at HFAPI014/20; missing remote history
HFAPI013 or interrupted HFAPI015 grants no replay. Same-class credential rotation
can recover without a stored bearer/digest. Only exact terminal evidence permits
pending-file unlink/fsync; retained lock inode is never removed. Preserve state
on rollback and follow [actual executor drain](deployment-centos-stream-10.md),
not client-service termination. [Decision 121](adr/decision-121.md) records the
required refinement and repository-versus-host acceptance boundary.

The module entrypoint treats SIGINT/SIGTERM as observation interruption, reports
HFAPI019 / exit 20 and the sanitized preserved-state path, and restores both prior
handlers. Library import and `run_scheduled` have no signal side effects. Stopping
the client unit therefore preserves recovery handles; it does not cancel the
server's accepted operation.

The signal handler latches the stop request; it must not raise an asynchronous
exception while the HTTP transport owns a lock. Owned request/observation and
persistence checkpoints classify the stop before another submission or terminal
pending-file removal. Poll and retry waits remain stop-aware. An in-flight HTTP
exchange retains its configured finite connect/read budget; stopping observation
does not cancel a transmitted request or change the server's operation outcome.

## Troubleshooting and rollback

| Code/result | Meaning and next step |
| --- | --- |
| HFAPI017 / exit 10 | Invalid settings/selection or TLS client setup; check client TOML, endpoint group, absolute paths and explicit CA source |
| HFAPI003 / exit 10 | Selected protected API credential is missing/unsafe/malformed; fix that source rather than falling back anonymously |
| HFAPI001 / 401 or HFAPI002 / 403 | Server authentication/capability refusal; use the correct REST class and configured source, never a Hub/MCP token |
| HFAPI018 / exit 10 | Unsupported/malformed/version/identity-inconsistent read response or pre-send protocol refusal; inspect compatible API/schema/expected archive identity |
| HFAPI019 / exit 20 | Connectivity/read budget or finite observation deadline; preserve any known operation ID and continue observation deliberately |
| HFAPI020 / exit 20 | Unusable post-transmission acknowledgement; retain original key/route and perform authenticated lookup without a new-key replay |
| HFAPI013 or HFAPI015 / exit 20 | Missing/expired or unfinished/interrupted outcome; preserve uncertainty and follow the [recovery runbook](recovery.md#preserve-four-kinds-of-authority) |
| Terminal domain Envelope | Preserve its command/run/error/partial-result exit classification; transport HTTP 200 is not domain success |

Client TOML requires integer schema 1 independently of archive/receipt versions.
An older client without API-option support can reject `--client-config` with
usage exit 2; keep settings and retained observation state through rollback.
Unsupported client options never authorize deleting credentials/history or
inferring that accepted work did not execute.

## Catalog client

`ApiClient.catalog_search(CatalogQuery(...))`, `catalog_facets(facet, query)`,
`catalog_entry(identity, ...)` and `catalog_variants(identity, ...)` return typed
catalog reads: `response` is the exact `ClientRead`, and `payload` is validated
schema-1 data (null only for a failed Envelope). Inputs use pure `CatalogQuery`
and `RepositoryIdentity`, without importing server or archive execution modules.
`iter_catalog_search`, `iter_catalog_facets` and `iter_catalog_variants` enforce
stable archive/policy/catalog/coverage identity, unique ordered entries, exact
known totals and finite page/aggregate budgets. Exhaustion or a stale/inconsistent
walk raises; it cannot become a partial successful collection. SDK single-page
methods retain cursors. Unicode query text retains its bounded original spelling
for transport while matching/cursor identity uses the normalized literal.

`catalog_refresh(CatalogRefreshRequest(...), key=...)` submits once through the
existing operation lane. Observe its original operation with `observe`/`result`;
`catalog_refresh_result` additionally returns the exact response with a typed
`CatalogRefreshResult` payload. Result data is independently validated without
a writer import. Missing
or malformed acknowledgements retain the original key/route and uncertainty.
Current capabilities and read wrappers remain unchanged; their existing reads,
write and operations permissions cover the additive interfaces.

### Browser Library reads

The [Library guide](web-ui/library.md) describes the current read-only browser
workflow. It uses the same typed catalog/status/inventory routes and shared
authority-scoped query controller, with no duplicate aggregate endpoint or
second fetch/cache implementation. The UI explicitly requests scope `all` by
default; the catalog API default remains `archived`.

Filter bookmarks use bounded URL fragments under the fixed Library shell route.
The existing shell refuses query strings. Fragments select only supported
catalog predicates and never choose a request authority or arbitrary route;
actual GET query parameters retain the strict API grammar. Dataset selection
clears model-only predicates. Search text preserves its original bounded Unicode
spelling for authoritative literal case-folding.
Browser fragment and encoded query ceilings are independently 8192 UTF-8 bytes.
Fragments omit opaque cursors and allow only tag-all/tag-any repetition; malformed
Unicode, controls and bidi override/isolate characters refuse. Page size defaults
to 25 and the interface offers 25/50/100, below the API's own page maximum.
Technical identifier normalization is ASCII-only, and browser numeric values
must fit JavaScript's exact safe-integer range without raising the server ceiling.

Main pages and facet pages remain independently bounded. The main walk retains
at most 32 cursor positions; explicit facet continuation replaces its displayed
page. Loaded-selector enrichment reads at most the first 100 revision records,
without hidden continuation; unavailable pairs remain unknown. A stale cursor discards
the old continuation with one visible first-page restart per refresh attempt;
a second stale response remains failed. Malformed/contradictory pages
and exhausted budgets remain refusals, never truncated successful collections.
Known matches, scoped coverage and loaded extent remain separate. Inventory
joins use validated type/ID/authority; logical sizes use the exact publication
pair. Changed current references cannot silently reattribute an older variant's
bytes or integrity. The inherited browser response/retention limits only lower
server and route ceilings; a smaller page does not guarantee the whole scan fits.

### Browser exact-publication details

[Repository details](web-ui/repository-details.md) resolve current as a separate
reference read, then bind each publication panel to the full type/ID/SHA/
publication tuple and matching generation. Stable repository routes retain a
complete pair and closed tab selection in bounded fragments. The typed client
already exposes exact manifests, catalog detail/variants and card reads; no new
REST endpoint or request-selected authority is introduced. Same-SHA repairs and
vanished retained pairs cannot redirect a selected read to current.

Session/selection changes invalidate superseded handles; old arrivals never join
the new identity. Supplemental failure does not erase independently validated
manifest/revision evidence. REST manifests remain whole artifacts with locally
paged file tables and explicit artifact/number/budget refusal. The manifest-file
digest comes only from available existing exact card provenance, not browser
reserialization. Revision confidence joins by exact publication; current status,
API health and metadata completeness cannot substitute. Activity shows only
bounded loaded archive history, without claiming a complete repository audit.

Leaving repository details releases its query subscriptions and aggregate
payload references, including ready results. The repository, exact publication
pair and tab can remain as navigation identity, but returning creates fresh
authenticated handles and rechecks selected-SHA membership before showing
publication data. Body-cache reuse across a full route exit is not guaranteed.
This lets another feature acquire the same exact query without bypassing the
active duplicate guard or changing query identities and shared limits. Pausing
starts no read and does not cancel or replay accepted operations.

### Browser managed configuration reads

The configuration editor reads the existing `GET /api/v1/config` projection
without an operational policy snapshot. Its outer `config_fingerprint` can be
null; the typed browser client accepts that null on this route while still
requiring the configured archive UUID and matching payload UUID. The exact
`base_revision` binds later managed edits and previews. A client must not invent
a fingerprint or substitute an operational fingerprint for that concurrency
identity. See the [configuration procedures](web-ui/configuration-and-tags.md).

Browser JSON POSTs use the `same-origin` request referrer policy so the browser
preserves the exact Origin required by Basic CSRF validation. Requests still
use same-origin mode, reject redirects and disable caching; GETs retain
`no-referrer`. The response-wide `no-referrer` policy and external-link isolation
remain in force. A client must not compensate by accepting a null Origin or
retrying a refused submission. See [decision145](adr/decision-145.md).


### Browser jobs and bounded history

The [Operations guide](web-ui/operations.md) composes the existing named typed
submission methods, original-operation controller and authenticated reads.
Installed/candidate sizing, sync, verification, diagnostics and offline refresh
retain their original route/command and scope; Basic admission still obtains
fresh protected host permission. A local form or valid candidate never grants
execution authority. Candidate-file sizing keeps strict bounded UTF-8 only in
RAM and never becomes a configuration editor/install path or saved request body.

Operation/run inventories explicitly load25-row pages with at most32 cursor
positions; events remain paged and gaps visible. A stale cursor requires explicit
restart. These are limited loaded histories, not reconstructed complete audits.
Report/result collections page locally without adding network authority; exact
run/operation/request IDs, historical policy and classified partial/busy/integrity
results stay distinct. HTTP200 or202 does not replace a domain result. Original
lookup, GET retries and stop-observing retain the existing finite session limits
and never resubmit a POST, cancel an executor or clear protected pending state.

### Typed durable Library jobs

The initial SQL adapters have their own `DurableJobClient`; adding their URLs to
the legacy operation route set would lose their distinct identity and outcome
contract. This Python client uses `/api/v2/jobs` for original-format jobs.
For an admission under `/api/v3/jobs`, use the [v3 job reads and actions](api.md#target-aware-durable-job-requests).
With the explicitly selected controller-owned service, use the existing
configured `ApiClient` transport. Selection requires the separately qualified
[authority transition](database-authority.md):

```python
from hfcache.client_jobs import DurableJobClient
from hfcache.job_models import JobSubmission, JobVerificationSubmission

jobs = DurableJobClient(api)
request = JobSubmission(schema_version=1, namespace="jobs-v1", selectors=())
submitted = jobs.submit("sync", request)
current = jobs.detail(submitted.acceptance.job.job_id)
progress = jobs.progress(submitted.acceptance.job.job_id)
events = jobs.events(submitted.acceptance.job.job_id, after=0)

verification = jobs.submit(
    "verify",
    JobVerificationSubmission(
        schema_version=1,
        namespace="jobs-v1",
        mode="revision",
        revision="model:example/model@" + "a" * 40,
    ),
)
```

Submission generates or retains a key before exactly one POST. Lost or malformed
acceptance raises `UncertainSubmission` with the original key/route; it never
retries that POST. Read/list/detail/history/lookup reuse bounded authenticated GET
transport, validate the job/archive/projected links and frozen specification
digest, and retain the exact metadata Envelope through `JobRead.response`.
Lookup uses the key header and the current principal; a fresh client can discover
jobs with `list()` without any local registry. The client cache is bounded and
never an authority for runnable work or outcome.

Sync and Plan freeze saved Library selection; Verify freezes its explicit
canonical `TYPE:ID@SHA` scope and policy with no transfer items. Verify requires
writer admission permission and executes only through the offline verifier role.
Other verification scopes remain refused. Attempt/phase/outcome events are typed
observations; original domain results and separately labelled reconciliation
evidence retain their distinct authority.

`progress()` returns a coherent `JobProgressSnapshot`; exact byte counters are
canonical unsigned64 decimal strings and unknown totals are null. `events()`
returns a finite ordered `JobEventPage`, with an explicit resnapshot requirement
after retention loss, verbose-history expiry or an execution change. Pass the
last execution identity as `epoch` when using a previous sequence. Reads never
resubmit work. The bounded client cache rejects identity changes, sequence or
heartbeat regressions and changed known terminal outcomes. An explicit epoch
resync can rebase a still-nonterminal observation; it cannot erase a known outcome.

Use `jobs.observe(job_id, timeout=300, on_snapshot=..., on_event=..., on_resync=...)`
to poll an existing job under one deadline. Callbacks receive a snapshot, one
typed event, or a resync page respectively. `result(job_id)` and successful
`observe()` return `JobRead[Envelope]`; `data` and `response.envelope` preserve
the original committed domain Envelope. A legitimate nonzero domain exit is
returned for the caller to classify, including verification exit 40. Pending or
uncertain result availability refuses with HFAPI015; expired verbose results use
HFAPI025 while compact state remains. Result validation binds the sealed attempt,
archive, frozen fingerprint, command, run, scope and stored digest. It never
constructs a new successful result from progress or elapsed time.

Use `outcome(job_id)` for compact state, item/attempt evidence and original
availability. `observe_terminal(...)` follows the same bounded GET workflow and
returns `JobTerminalObservation`: `outcome` is the real aggregate read, and
`original` is an exact whole-job original read or null. This handles queued
cancellation and recovered/partial outcomes without inventing a domain Envelope.
`attempt_result(job_id, attempt_id)` binds an original to that attempt's own
fingerprint and immutable subset. A partial original is never presented as the
outcome of the whole job. Expiration retains compact identity and result digests.

`cancel(job_id, key=...)` performs one keyed POST and returns its retained key
plus recorded cancellation metadata. Running cancellation remains requested until
stop/effect proof. `cancellation_by_key(key)` is GET-only. `retry_failed(job_id,
key=...)` admits a linked child for eligible failed historical items and their
original pins; `retry_by_key(key)` observes the child. Both action namespaces are
principal scoped. An uncertain acknowledgement retains its original route/key
and never automatically repeats the action. A fresh client can use discovery
and these GET lookups without a browser registry.

Typed `schedules`, `schedule`, `save_schedule`, `delete_schedule` and
`schedule_decisions` methods use the fixed resource routes and CAS versions. The
existing bearer-only ApiClient profile cannot gain Basic administration through
those methods; the server returns403. Schedule administration uses the existing
Basic browser/HTTP boundary. A lost CAS reply retains resource ID/version for
observation and never automatically replays PUT/DELETE.

The browser durable observer uses the separately bounded authenticated SSE path
with JSON polling fallback. It scopes all state to API/authentication identity,
aborts hidden/offline or changed-scope observation, and uses no browser storage
prerequisite. Reconnect uses only GETs. Streams are finite and release SQL leases
before network waits. See the [event reference](jobs.md#advanced-event-observation)
for retention, cursor, privacy and connection budgets.

Browser callers supply the immutable constructor option `authenticationMethod`
(`basic` or `bearer`) from their known authentication profile before new durable
job mutations, own-key lookups or schedule CAS writes. An absent profile refuses
before transmission. Own receipts/keys and current schedule-write responses bind
method, credential class and subject together; a Basic subject can legitimately
equal a bearer subject string, so subject text cannot identify the method.
Known-ID reads retain whole-archive visibility, including another principal's
job, and cancellation metadata retains the target job's original principal.
Server authentication and protected grants continue to determine permission.

Browser contracts identify durable202 responses as `job_acceptance`, separately
from legacy `acceptance`. Legacy submit/read adapters refuse the wrong kind.
Generated job decoders do not add a callable UI workflow or MCP tool. The audited
wire grammar supports only the four pinned closed job enums; original JSON
validation, rather than coercion, defines their input semantics.

## Read multiple storage targets

Select `--read-profile target-qualified` or set `read_profile = "target-qualified"`
in the API client configuration. The client negotiates `/api/v3/reads/profile`
and checks its original archive UUID against `expected_archive_id`. Use the
global `--target-id` to select observed data. On aggregate repository and catalog
reads, `--desired-target-id` selects entries by configured destination. An
unfiltered qualified inventory covers the registered targets. Exact publication,
report, variants and verification estimate reads require a named target.
The JSON response preserves the per-target observations and publication locator.
An explicit target selector cannot be sent to another API profile, a write, or
a local command. A qualified request refuses an unsupported read operation.
Complete page walks pin the selected target/archive pairs, catalog generations,
last reconciliation times and storage observations. If a target refreshes
between pages, start a new walk to read its current placement evidence.
Each session checks target IDs against archive UUIDs.
Python consumers can pass the locator from an earlier successful read as
`expected_publication` on a subsequent exact `ApiClient.read(...)`.
The client compares the entire locator before returning the publication.
The legacy and indexed profiles continue to address the adopted original.

For example, list observed repositories on the adopted archive, then list
repositories whose saved destination is that archive.

```bash
hfcache --client-config /etc/hfcache/client.toml --read-profile target-qualified --target-id default --json list
hfcache --client-config /etc/hfcache/client.toml --read-profile target-qualified --desired-target-id default --json status
```
