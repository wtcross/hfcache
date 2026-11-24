# Tags and local discovery

Use configured tags to organize models and datasets, then search local archived
observations through REST, the API-backed CLI or five explicit read-only MCP tools.
In legacy live reads, tag edits are visible immediately, including disabled and
unpublished entries; use scope=configured or scope=all. The separately versioned
[indexed profile](#indexed-observations) shows last-observed curation after
background reconciliation. Technical evidence comes from bounded static
inspection during sync/repair or an explicit writer-only offline refresh.
Existing inventory, immutable artifacts and the original nine MCP calls retain
their behavior. Discovery never downloads, loads models, verifies payloads or
installs configuration.

The [browser Library](web-ui/library.md) presents these existing local
reads, with explicit configured/archived/all and current/retained scopes. Its
default repository scope is `all`, sent explicitly rather than changing the
API's `archived` default. Search, paging and loading more facets never submit
refresh or other jobs. [Repository details](web-ui/repository-details.md) pin
derived panels to an exact retained publication and preserve authoritative
inventory when supplemental metadata is unavailable. The interface adds [bounded README display](web-ui/readme-cards.md#read-a-card-in-repository-details).

## Find and inspect a repository

Use the authenticated client from the [quickstart](quickstart.md), retaining its
`H()` wrapper and `quickstart-client.toml`:

```bash
H search --scope configured --tag coding
H search --type model --format gguf --quantization Q4_K_M
H catalog show model:organization/model-name
H catalog variants model:organization/model-name
```

Replace the repository placeholder with a returned ID. `configured` includes
enabled, disabled and unpublished entries. Technical search uses retained
observations; select an exact SHA/publication pair when examining variant detail.
A representative summarizes a repository and does not describe every retained
variant. Preserve coverage and tag provenance when interpreting results: zero
known matches with partial or unknown coverage do not prove absence.

The [Library guide](web-ui/library.md) gives the equivalent browser workflow.
Discovery transfers metadata only. Follow [consumer copying](consumers.md) to
obtain files and verify them independently.

## Reference navigation

The sections below define [card capture](#repository-card-design),
[operator tags](#operator-tags) and [durable supplemental records](#durable-supplemental-records).
Use the [CLI](cli.md), [API](api.md) or [MCP](mcp.md) reference for exact transport
arguments, response fields and pagination rules.

## Repository card design

Writer capture and exact card API reads preserve publication identity. Existing technical
observations retain declarations; an independent
[RepositoryCard schema 1](schemas.md#181-repositorycard-schema-1) extends the
optional namespace with
`cards/<type>/<namespace>/<name>/<sha>/<publication_id>.json`, using existing
plural `models`/`datasets` grammar. It does not widen old observations/manifests,
change publication or verification confidence, or make leftover records authority.
See [decision 142](adr/decision-142.md) and [UI availability](web-ui/README.md).
The [README guide](web-ui/readme-cards.md) describes refresh and exact reads.
Browser rendering has its separate [decision155](adr/decision-155.md) policy and
acceptance requirements; API availability alone does not establish browser safety.

Joined writer-owned sync/repair and existing `technical=true` offline refresh
capture only root manifest-listed `README.md` through no-follow ordinary-file
access. Source bytes must fit 1 MiB and their bounded fresh SHA-256 must agree
with the manifest's expected digest before presentation retention. This narrow
source-copy check is not whole-publication verification and cannot update
integrity confidence. No other payload hashing, live Hub fetch, arbitrary file
selection or separate card-refresh route is authorized.

Registered or recognized secrets anywhere in the original source suppress the
whole presentation, including secrets in omitted front matter or code. Capture
retains an inert Markdown subset, omits leading YAML front matter, and replaces
Markdown images with fixed placeholders. Raw HTML/MDX outside supported code
and ambiguous or unsafe link syntax are unsupported; there is no looser parser.
Ordinary safe Markdown links, relative/fragment targets and bare HTTP(S) URLs
remain inert source, without fetching or resolving them during capture.
Sanitized Markdown's UTF-8 bytes and JSON-encoded string each fit 1 MiB; the
entire canonical record fits 2 MiB.
Charge actual failed/source reads to the shared 64 MiB read ceiling, all parsing/
suppression work to the eight-million-step ceiling, and all attempts/writes to
the existing 4096-record/128 MiB serialized aggregate budgets. Byte expansion
and whole-record limits are independent; a raw-source limit does not establish
safe output size. Whole records remain independently atomic under the same
writer/preflight/unfinished-journal guards. Unsupported/malformed existing state
is preserved and refuses replacement.

States distinguish present, absent README, unsupported, oversize, unsafe and
failed capture. Absent means the authoritative manifest lists no root README;
it is normal and emits no card warning. Non-present states retain no Markdown or
presentation digest and never undo valid archive publication success. Capture
failure or incomplete presentation uses existing bounded `HFWRN011` warnings.
Existing refresh request/result shapes remain unchanged: observation statuses
and counts still describe structured observations, not card writes. A card
warning makes refresh partial when an observation or tag snapshot was written;
the existing no-write rule otherwise yields failed. A card write cannot inflate
`observations_written`, `records_failed` or `technical_incomplete`.

The authenticated exact card GET reads only adjunct plus authoritative
metadata, using existing bounded reader/lease rules. It never opens payloads,
resolves credentials, refreshes or contacts Hub. Retained noncurrent exact publications
may be read only when current reference rules authorize them. Pruned, purged or
repaired-away identity is 404 with no current-instance fallback. Invalid adjunct
identity/schema/bounds is an error, never successful empty content. Its explicit
`not_captured` state describes a missing adjunct, not a durable card record.
The strict read projection preserves authoritative identity for `not_captured`,
with null capture time/version/body/digest and no diagnostics. Source identity
comes from the manifest without opening README. The complete response fits2MiB
and the configured response bound; malformed/unsafe adjuncts and exhausted work
are errors. The original metadata lease covers encoding/send/disconnect; GET
acquires no writer lock and creates no files. See the
[read projection](schemas.md#card-read-projection-schema-1).

The browser rendering contract uses bounded inert React Markdown/GFM with a reviewed
allowlist; no raw HTML/MDX, SVG, scripts, iframes, forms, handlers, unsafe protocols,
remote plugins, code execution or automatic external images/fonts. External assets are
placeholders, never an arbitrary image proxy. Safe relative links resolve to
pinned upstream repository/commit; external links use `noopener noreferrer`.
Prefix heading IDs against DOM clobbering. A source toggle shows labelled sanitized
presentation only. Pre-parse 64 KiB admission and the finite structural/AST limits
in [decision155](adr/decision-155.md) may refuse formatting while preserving exact
sanitized source under its existing 1 MiB bound. Capture already omitted front matter;
rendering cannot strip or rewrite verified bytes under the old digest. These are
required controls; source and installed/browser conformance remain separate from capture.

## Operator tags

Repositories have one optional direct `tags` list. Tags organize models and
datasets; they do not grant access, select files, change retention or schedule
downloads. There are no categories, groups, expected variants, hierarchy or
separate editable annotation store. Upstream declarations and technical metadata
remain separate from operator tags.

The shared normalizer accepts a list or tuple of at most 64 strings before
deduplication, each at most 128 raw characters. Trim outer ASCII spaces, lowercase
ASCII letters and require `[a-z0-9][a-z0-9._:/-]{0,63}`. Reject invalid values
without echoing their contents. Sort and deduplicate canonical values. Colons and
slashes have no path, wildcard or inheritance meaning. Omitted and empty lists
are equivalent. Never put credentials in tags.

Current validated configuration supplies tags, including empty lists, for enabled
and disabled repositories. Unmanaged retained repositories use only an actual
last writer-observed snapshot (`tag_origin=last_observed`), or expose empty tags
with `tag_origin=unknown`. Current configuration has `tag_origin=configured`.
Expose nullable `tag_observed_at`; historical observations are never current
configuration. Removing an entry before capture cannot create historical labels.
A surviving snapshot cannot resurrect a purged repository.

The existing operational policy fingerprint excludes tags and keeps its original
canonical representation. A separate curation fingerprint hashes a schema-1
canonical representation of all configured `(type, id, normalized tags)` entries,
including empty and disabled entries, sorted by identity. Candidate installation
continues to compare complete candidate and base bytes, never policy hashes alone.
The [managed configuration API](web-ui/configuration-and-tags.md)
supports guarded edits and exact-preview application while preserving protected
fields and original outcomes. It introduces no separate tag store or tag CRUD
endpoint. Library filtering itself neither edits tags nor installs configuration;
the structured browser editor opens the same managed workflow explicitly. Detail
tag editing changes current configured curation independently of the selected
publication; it never edits immutable manifests or historical snapshots.
Unmanaged historical tags require explicit reconfiguration with a complete entry.
A disable/remove application preserves archived bytes, and current tags become
visible through subsequent existing reads without a catalog-refresh mutation.

## Durable supplemental records

The approved extension is beneath `published/metadata/`:

```text
tags/<type>/<namespace>/<name>.json
observations/<type>/<namespace>/<name>/<sha>/<publication_id>.json
cards/<type>/<namespace>/<name>/<sha>/<publication_id>.json
```

Type path components use the existing plural `models`/`datasets` grammar. Only
central layout builders and validated identities may construct these paths.
`RepositoryTagSnapshot` schema 1 records kind, archive UUID, repository type/ID,
canonical tags, observation time, curation fingerprint and
`source=installed_config`. It is authoritative only for last-observed historical
labels, which must be backed up; they cannot be reconstructed from present config.

`PublicationObservation` schema 1 records kind, archive UUID, repository type/ID,
SHA, publication ID/generation, manifest locator/digest, extractor version/time,
status, selected attributed sources, model variants or dataset declarations and
bounded diagnostics. Sources must belong to the complete authoritative manifest.
Observations are derived interpretations, never publication or integrity evidence.
Existing manifests, references, verification confidence and trees stay unchanged.

`RepositoryCard` schema 1 binds its separate sanitized presentation or explicit
non-present state to the exact publication and manifest. It never embeds a body
inside a structured observation or rewrites immutable source files.

All three families require strict fields, bounded strings/collections,
deterministic ordering and independently versioned atomic JSON. Unsupported,
malformed or unsafe existing canonical records refuse replacement and remain preserved.
Selected corrupt records refuse reads; absence means missing coverage. Only
temporary siblings named `<canonical-name>.tmp-<16 lowercase hex digits>` may
be ignored; unknown siblings are refused. No aggregate on-disk index is
introduced. Pruned/purged records may remain inert; automatic garbage collection
is outside this contract.

Each record replacement and approved directory creation is an independent,
idempotent unit under the common local writer lock, initialized archive identity,
storage preflight and unfinished-journal guards. This narrowly excepts these
adjuncts from journal-before-mutation. Use temporary sibling, file fsync, atomic
replace and parent fsync. There is no multi-file atomicity or journal replay.
Crashes can leave mixed observation times, always whole visible records. The
exception does not cover any existing transaction, verification catalog, tree,
manifest, reference, prune, repair or initialization. An existing valid archive
may acquire this namespace through writer work; never rerun initialization.

### Sync and repair capture

Production sync captures after all download producers join and retention finishes,
before recording its repository results and report. The exact caller-owned sync
journal may remain open only at `journals_reconciled`; other unfinished journals
refuse supplemental writes. A repair journal waiting at `repair_committed` is
safe only with its canonical, matching pending retirement record and exact
retained replacement manifest. Its grace cleanup remains open. Corrupt journal
schemas, identities and unsupported checkpoint order refuse capture. The exact
successful committed prune sequence from before 2026-07-27 remains valid resolved
history under [decision166](adr/decision-166.md); only the later
`containers_removed` boundary is absent. Its actual completion timestamp and
null error remain mandatory. This recognition never exempts unfinished work,
unknown sequences or today's writer from the current checkpoint requirements.

Capture reads the current validated installed curation once under the same lock,
after the archive work, and projects only tags, source fingerprint and time.
The admitted operational policy, repository selection and credentials remain
unchanged. A source that changes archive authority or cannot be validated does
not fall back to stale tags; technical extraction can still proceed. Removal
before capture creates no historical labels and leaves any prior snapshot intact.
Present empty or disabled entries can replace their tag snapshots.

Retained-SHA sync refreshes observations and cards without a new download,
publication ID or generation. Repair captures its exact replacement and preserves
the retired instance's manifest and adjuncts. Observation and card writes are
independent; a whole record from either can survive failure of the other.
Optional capture errors produce `HFWRN011`
and missing or failed coverage; they never roll back or reclassify valid
publication integrity, swallow domain errors or change its successful exit code.
Existing repository statuses retain their archive meaning; a newly published
revision with supplemental warnings uses `completed_with_warnings`.

One invocation shares all extraction ceilings across publications, plus a
4096-record attempt ceiling and 128 MiB aggregate serialized-record ceiling.
Failed attempts count. Curation projection refuses more than 100,000 configured
repositories. Each write checks available capacity for the serialized record
plus a 64 KiB directory allowance. Exhaustion preserves earlier whole records
and reports incomplete capture; near-reserve `HFWRN005` warnings remain visible.
No deferred callbacks, background writers,
dependency downloads or additional pruning are introduced.

### Offline refresh service

Refresh accepts at most 256 raw canonical whole-repository selectors, deduplicated
and sorted by identity; revision suffixes, paths, unknown identities, invalid
revision scopes, non-boolean flags and both outputs disabled refuse. Empty
selection means current configured identities plus repositories with authoritative
retained per-SHA refs. Metadata snapshots and orphan instance directories
cannot create scope. Current revision selection follows the explicit current ref
and its matching retained ref, never the greatest generation.

The service acquires the common guard once, obtains fresh installed curation and
resolves all scope/result bounds before writing. It uses the admitted storage and
archive authority. Unavailable fresh curation refuses without a stale fallback.
Bounded journal checks refuse unfinished or operator-required work; refresh never
applies recovery, repair, prune or cleanup as a side effect. A committed repair's
validated pending retirement remains safe as above. Existing preflight probes
retain their normal behavior.

At most 256 repositories and 512 publications fit one refresh, with a 1 MiB
result budget reserved before mutation. One bounded metadata reader and the
shared invocation extraction/write budgets cover the full operation. Tag-only
refresh can capture disabled or unpublished entries. Unmanaged tags are explicitly
skipped and existing historical snapshots remain intact. Technical work without
a retained publication is explicitly skipped. Each record independently reports
write success or failure; writing an unsupported/failed observation succeeds as
a record while remaining incomplete technical coverage. Partial writes remain
visible with exact publication identity and counts. No successful truncation,
network, credential resolution, publication integrity hashing, configuration write
or separate background work is permitted.
The [card capture contract](#repository-card-design) narrowly allows a bounded
README source-copy SHA-256 comparison during technical capture; it grants no
publication verification or confidence update. `technical=true` requests both
structured observations and cards under the shared invocation limits, without
adding a cards flag, endpoint or result field. Card warnings do not manufacture
observation rows or alter the meaning of their existing counts and statuses.

## Static extraction and variants

Only writer-owned post-publication work and explicit offline refresh may read
payload metadata. Use exact manifest-listed ordinary files with no-follow access.
Never execute code, loaders, YAML objects, model libraries or external URLs.
Initial ceilings are 1 MiB per README/JSON source, 64 MiB actual metadata reads and
4096 candidates per publication, structural depth 64 (JSON 32) and retained text
64 KiB, preferring summaries of 2048 characters. Counts, skipped values, seeks,
aliases and aggregate sync work must also be bounded before allocations.
The structured declaration ceiling of 64 KiB remains unchanged; the independent
card presentation has its own UTF-8, JSON-string and whole-record bounds above.

The `static-1` declaration parser uses only the standard library. It accepts a
root `README.md` front matter block and manifest-listed `config.json`,
`adapter_config.json`, `dataset_info.json` and `dataset_infos.json`, including
recognized JSON files within subdirectories. YAML support is deliberately limited
to block mappings/sequences, quoted/plain scalars and simple scalar flow lists
(including JSON string lists). Mixed quoted/plain flow lists, anchors, aliases,
merge keys, custom tags, block scalars and complex flow structures are unsupported. All physical lines count
toward a 20,000-line ceiling, and skipped content counts toward a 100,000-token/
node ceiling before containers are allocated. JSON rejects duplicate keys,
nonfinite numbers and invalid Unicode. No looser parser is attempted.

Only task, language, license, base-model and upstream-tag strings are retained.
Dataset configuration, split and feature names come from recognized declaration
contexts; `configs[].data_files[].split` is a declaration even when its path is
external or absent. Filename extensions can suggest formats, excluding recognized
metadata JSON files; payloads are not opened to confirm dataset formats.
Summaries contain at most 64 values per source field and 2048 characters per
value, with a 64 KiB aggregate retained-text ceiling. Sources retain exact path and
manifest-expected digest, without claiming a fresh integrity check. Registered
secret values and recognized credentials are suppressed before retention.

Extraction status is `complete`, `partial`, `unsupported` or `failed`. Missing
optional declarations are not failures. Unsupported/failed fields stay unknown.
An unsupported construct yields `unsupported`, malformed/unsafe input or exhausted
limits yield `failed`, and independent useful observations surviving either yield
`partial`. Diagnostics are fixed classifications without rejected source contents.
The supplemental warning class is `HFWRN011`; warnings do not change integrity or
the successful publication exit classification.

Writer metadata work has an eight-million-step ceiling and 100,000 manifest
members per publication. The byte/candidate ceilings above still apply. Header
access uses unbuffered descriptors: accounting measures returned bytes without
user-space read-ahead into tensor data. Exhaustion is explicit incomplete
coverage; it does not bypass the limits or change publication evidence.
Supplemental extraction failure warns without invalidating a valid publication;
producer work must still join before releasing the lock. Dataset formats and
static split/configuration/feature declarations remain attributed observations,
never inferred physical splits, row counts or external payload completeness.

A model variant identifies one logical member set in one exact publication.
Expose deterministic variant ID, format, encoding, quantization scheme/method,
nullable known bits, role, members/count, known weight bytes, completeness,
evidence grade/sources and diagnostics. Completeness is `complete`, `incomplete`
or `unknown`. Supported complete primary-model variants alone satisfy positive
technical searches. Availability describes retained declared content; it is not a
fresh filesystem/hash check or runtime/hardware compatibility claim.

GGUF is a format. Recognized header mappings establish `ggml` method and exact
scheme; filenames alone cannot prove quantization. F16/F32 are float encodings.
Only explicit agreeing split identity/count/indices within the same publication
form a complete shard set. Ambiguous, contradictory, auxiliary, adapter and
projector candidates remain inspectable without becoming primary-model matches.
AWQ/GPTQ declarations bind to an unambiguous same-directory weight bundle and
validated manifest-contained index members. A declaration/index/LFS pointer alone
does not establish complete weights. Safetensors format is independent of method.

### Supported GGUF interpretation

The reader accepts version 3 little-endian headers. Big-endian files, other
versions, unknown/removed/guessed enums and unsupported tensor types remain
inspectable candidates. Pinned primary references are the
[GGUF structure](https://github.com/ggml-org/ggml/blob/6af560d55df03ad92116e3c0a697779584477e85/docs/gguf.md),
[file-type and tensor-size enums](https://github.com/ggml-org/llama.cpp/blob/412a363c655b479279d3050d0d1c67a5733697b4/gguf-py/gguf/constants.py)
and [split writer](https://github.com/ggml-org/llama.cpp/blob/8f97d82da33b5f4262a87b9c4208298378b8a165/tools/gguf-split/gguf-split.cpp).
No executor or GGUF package is imported.

| `general.file_type` values | Encoding/scheme in corresponding order |
| --- | --- |
| 0, 1 | F32, F16 (float encodings; no quantization method/scheme) |
| 2, 3, 7, 8, 9 | Q4_0, Q4_1, Q8_0, Q5_0, Q5_1 |
| 10–18 | Q2_K, Q3_K_S, Q3_K_M, Q3_K_L, Q4_K_S, Q4_K_M, Q5_K_S, Q5_K_M, Q6_K |
| 19–24 | IQ2_XXS, IQ2_XS, Q2_K_S, IQ3_XS, IQ3_XXS, IQ1_S |
| 25–31 | IQ4_NL, IQ3_S, IQ3_M, IQ2_S, IQ2_M, IQ4_XS, IQ1_M |
| 32 | BF16 (float encoding; no quantization method/scheme) |

Known quantized mappings use method `ggml`. Nominal bits are 4/5/8 for the
corresponding simple Q schemes and 16/32 for float encodings; mixed K/IQ schemes
retain unknown bits. Tensor types support offset arithmetic and negative
contradiction checks, never inference of an exact majority scheme. A quantized
declaration with only float/integer tensors, or a float declaration containing
quantized tensors, cannot become a complete positive variant. Declared float
encodings require the corresponding tensor kind; F32 permits only F32, while F16/
BF16 may also include F32 tensors.

Every metadata key is a bounded ASCII hierarchical name; duplicate keys fail.
Headers cap metadata/tensor counts at 100,000, array elements at 1,048,576,
nesting at 64 and individual strings at 64 KiB (keys 256 bytes, tensor names
64 bytes, retained identities 2048 characters). Ignored arrays/strings consume
the shared work/byte budget; no array is allocated from an unchecked count.
Alignment must be a multiple of eight at most 65,536. Tensor dimension products,
aligned offsets, nonoverlapping extents and file bounds are checked from header
data; neither padding nor tensor bytes are read.

Split grouping requires the exact publication, directory and entire canonical
filename prefix before `-00001-of-00002.gguf`. Every member must explicitly agree
on zero-based `split.no`, positive `split.count`, and `split.tensors.count`, with
the complete unique index range, matching filename ordinals and total tensor
count. Duplicate tensor names across shards refuse completeness. Shard zero
owns model/scheme declarations; later shards may omit them, but present values
must agree. An empty tensor table in shard zero is valid for a complete nonempty
set. Missing shard zero, conflicting/missing metadata or different directories/
prefixes cannot be combined. Source attribution identifies the declaring shard.

Primary role requires a recognized model architecture and model/default type.
Explicit adapter/projector/imatrix headers and LoRA tensor names suppress primary
role. Conservative `mmproj`, `mtp-`, adapter/LoRA and canonical `-LoRA`/`-vocab`
filename hints only downgrade role. Unknown roles stay visible with incomplete
coverage; zero-tensor standalone files are not primary weight sets. Completeness
describes the retained declared member set and header bounds, never tensor
integrity, model loadability or runtime compatibility.

### Supported scoped weight declarations

The supported producer schema is an explicit `quantization_config` object in a
same-directory `config.json`, with literal `quant_method=awq` or `gptq`, strict
integer `bits` and optional `group_size`. The primary pins are
[Transformers configuration](https://github.com/huggingface/transformers/blob/0bc252863a4e5c0e709893664cc57369ebcd7353/src/transformers/utils/quantization_config.py)
and [index resolution](https://github.com/huggingface/transformers/blob/f4410762062c274fb53471e551e62b377df44cc1/src/transformers/utils/hub.py).
The initial AWQ subset requires explicit 4-bit declarations; GPTQ accepts explicit
2/3/4/8 bits. Missing/invalid/unsupported widths stay unknown; runtime defaults are
never filled in. Group sizes are positive integers or `-1` (per-column, represented
as null with `per_column_group_size`). An absent group stays null with
`group_size_unknown`. Dynamic per-layer layouts are unsupported.

Format is independent: `safetensors` or `pytorch_bin`, method `awq`/`gptq`, nullable
scheme/encoding and declared nominal bits. Missing quantization declarations
never establish unquantized weights. A primary role requires a recognized static
model type; adapter configuration/names and projector/sidecar names only downgrade
role. No runtime class is imported or instantiated.

One directory may bind one canonical singleton (`model.safetensors`,
`pytorch_model.bin`, or attributed adapter equivalents) or one recognized
`model.safetensors.index.json`/`pytorch_model.bin.index.json`. An index must have a
nonempty `weight_map`; repeated filename values across tensor keys are normal and
count once. Duplicate JSON keys, aliases/escaping/nested paths, known optimizer/
training artifacts, absent members and mixed formats refuse completeness. Members
must be canonical same-directory manifest names. Named shard ordinals/counts must
form the complete set. Shards without an authoritative index remain candidates.
Multiple alternatives/index formats/extra weights in one directory are ambiguous;
a malformed index never falls back to an available singleton. Independently
configured subdirectories remain separate; root declarations never apply to child
weights. Bytes total the identified members once, including their headers.

Git-LFS pointers, empty/truncated/unsafe members and contradictory headers are
not available sets. Safetensors reads only its bounded length-prefixed JSON header
using the [pinned format](https://github.com/huggingface/safetensors/blob/62e4d8b86063a6e5f8967547fa09a09f67420e2a/README.md#format):
known byte-sized float/integer/bool dtypes, bounded shapes and overflow-safe
products, exact nonoverlapping offsets and full declared data coverage. Header
bytes stop before tensor content. A declared quantized set requires some nonempty integer
storage in those headers; float-only storage is insufficient. Unknown dtypes and
oversized headers remain unsupported. Binary members use only an eight-byte
ZIP/pickle-container sniff (or bounded LFS-prefix detection) and a conservative
128-byte minimum; no archive or pickle deserialization occurs. These checks
establish bounded static declarations and members, never tensor correctness or
functional compatibility.

Standalone legacy `quantize_config.json`/`quant_config.json`, including sidecars
beside a nested declaration, are unsupported pending an explicit producer-schema
extractor. Custom unindexed basenames, nested index members and other layouts
remain attributed candidates. A quantization config without weights records
missing coverage; an ordinary config without optional weight candidates is not
an extraction failure. Work/source/member limits apply across every scope.

## Queries, coverage and pages

One bounded transport-neutral read service owns exact predicates and projections.
Reads are lock-free, write-free, network-free and never open payload files, hash,
refresh, resolve credentials or instantiate a writer/Hub capability.

| Field | Meaning |
| --- | --- |
| `repository_type` | Optional model/dataset; omitted searches both |
| `q` | At most 256 characters, case-insensitive literal substring of ID/tags |
| `tags_all`, `tags_any` | Shared-normalized exact sets; empty adds no constraint |
| `tag_source` | `current_or_last_observed` default, or `current_only` |
| `scope` | `archived` default, `configured` or identity-deduplicated `all` |
| `revision_scope` | Explicit `current` default or authoritative `retained` refs |
| `format` | Exact normalized format identifier |
| `quantization`, `quantization_method` | Exact scheme/method identifiers |
| `bits` | Strict integer 1–64 |
| `max_variant_bytes` | Strict nonnegative bounded logical weight bytes |
| `limit`, `cursor` | Bounded pages with existing stale-cursor refusal |

Fields combine with AND; every technical predicate must match the same variant
in the same publication. Unknown valid values yield zero known matches. Explicit
dataset plus model-only filters refuses; omitted type with such filters selects
models. Dataset format filters use observed dataset formats. `current_only`
excludes historical labels from predicates, tag text and facets, preserving
attributed detail. Configured scope includes disabled/unpublished entries;
snapshot-only records never add entries.

Return one repository hit sorted by `(type, id)`, state, tags/provenance,
coverage, exact `matching_variant_count` and at most one deterministic
representative variant. Page the full variant set separately. Exact detail uses
both SHA and publication ID or neither; vanished identity never falls back.
Dataset summaries do not invent model fields.

Schema-1 catalog payloads inside existing Envelope/read wrappers carry catalog
identity, entire scoped coverage, exact known total and paged entries. Coverage
counts known/unknown tags and eligible publications by missing/usable/partial/
unsupported/failed technical state. Incomplete coverage explicitly qualifies
zero known matches: it is not proof of absence. Exhausted scan/read/wire budgets
refuse instead of truncating success. Sanitize registered secrets before matching,
counting and digesting; hidden substitutions cannot influence cursor identity.

Facets select one of `tag`, `format`, `quantization_method`, `quantization`. Apply
the full query, then count distinct matching repositories per value from eligible
matching variants, never unrelated variants/shards/revisions. Sort values and page.
Cursors bind normalized scope, route/tool, exact selectors, archive/policy identity,
visible curation, authoritative refs, observations, coverage and ordering. Relevant
edits/repair/prune/enrichment refuse continuation. No global snapshot is promised.

The read projection withholds opaque curation fingerprints (`null`): historical
fingerprints can encode labels outside the visible projection. Catalog identity
instead hashes visible policy, labels and exact publication summaries. Secret-bearing
labels, source values and paths are suppressed before predicates and counts; a
variant with suppressed membership is omitted as a whole. Nullable sensitive
technical values become unknown. Such suppression qualifies coverage as partial.
Unknown extractor versions cannot establish positive technical matches. The
representative is the first eligible match ordered by generation, SHA, publication
ID and variant ID. Explicit SHA/publication detail selects that exact retained
instance regardless of the default current scope; both selectors are required.
Queries share finite metadata budgets and a 32 MiB visible projection ceiling,
including rows beyond the requested page. Oversized detail refuses rather than
silently dropping observations.

Every legacy authoritative read still opens its metadata through the contained
no-follow reader and charges the current query's entry/byte bounds. Strict
parsing may reuse a frozen reference or manifest only for identical fresh bytes,
under the fixed process-local bounds in [the parsing decision](adr/decision-157.md).
Current/retained membership, generation, archive identity and observation binding
are rechecked independently. Parser reuse cannot supply a missing file, accept
changed bytes or bypass an exhausted read budget.

In the legacy profile, Library preserves those server predicates and distinguishes
scoped coverage, known matching repositories, loaded table rows and loaded facet
values. Facet
totals are not table totals. It joins separately read status/inventory by type/ID
and authority, and byte facts by the complete SHA/publication pair; reads do not
form an atomic global snapshot. A retained representative cannot borrow current
publication size or integrity. Logical bytes are not physical disk use and cannot
be summed into storage savings or hardware-fit claims. Bounded fragment filters
are browser navigation only; actual API requests use the existing allowlist.
Compact Library presentation keeps the applied query and incomplete-coverage
qualification visible. Disclosure state changes no predicate, fragment, selection,
form value or read. Mounted hidden fields participate in explicit Apply; invalid
hidden fields must be revealed for direct correction. Unsubmitted form edits
remain distinguishable from applied evidence scope.

Ordinary browser Next/Previous may reuse its existing bounded decoded facet
pages only after a fresh main catalog response establishes compatibility. Require
unchanged normalized filter intent including page size, authenticated generation
and API authority, archive/configuration context, catalog identity and the entire
scoped coverage. The operational fingerprint alone cannot establish unchanged
curation or publication membership. Retain compatible manually loaded facet pages
and their finite continuation meaning; missing, failed or incompatible facets
need fresh bounded reads, with incompatible continuations retired. Initial reads,
changed filters/page size, explicit Refresh and authentication/context changes
obtain fresh facets. Explicit Refresh requests new evidence even when identities
match. Row inventory/status/revisions remain fresh and exactly joined. Reuse
neither creates a global snapshot nor expands two-reader batching, existing
retention/response/page/retry/time limits. These browser evidence checks do not
relax any server metadata-read or parser-memo requirement above.

The [indexed Library](#indexed-observations) composes rows, requested
facets, counts and coverage in one SQL read. Its subsequent pages keep the selected
generation and exact publication identities without request-time archive reads.

## Transport and refresh boundary

Authenticated REST reads are `/catalog/search`, `/catalog/facets`,
`/catalog/repositories/{type}/{namespace}/{name}` and its `/variants` child under
`/api/v1`. REST maps repeated `tag_all`/`tag_any` and `type` to shared fields.
Retain strict unknown/repeated scalar/body/numeric/path rejection, authentication,
finite response budgets and existing wrappers. Readers/writers may read.

Writer-only `POST /catalog/refreshes` uses existing keyed serialized operations,
receipts and exact result observation. Strict body fields are whole-repository
`selectors` (default`[]`), `revision_scope` (`current` or `retained`, default
`retained`), `tags=true` and `technical=true`, with at least one boolean true. Empty selection means configured/retained union; unknown
selectors refuse. Fresh scope and installed curation are checked after lock wait
without replacing admitted operational authority. Unpublished technical work is
explicitly skipped; tag-only capture is valid. Refresh never downloads, verifies,
repairs, installs config or increases integrity confidence. A new capture needs a
new key; replaying a key observes the original operation.

The browser's [Refresh offline metadata job](web-ui/operations.md#verification-and-metadata-scope)
uses this same keyed route and original recovery. Full refresh scope includes
configured and retained archived identities, not only the visible Library page.
Reading or paging Library/detail/history never starts refresh implicitly.

The independent client and CLI expose search, tag facets, catalog detail/variants
and writer refresh through REST, preserving JSON evidence, qualified human output,
complete bounded collection and uncertain-operation handles. No local fallback.
The optional MCP interface exposes five additional read-only discovery tools: `search_models`, `search_datasets`, `get_catalog_entry`,
`list_model_variants`, `get_catalog_facets`. Existing nine tools remain unchanged.
No MCP refresh/mutation, resources, prompts or generic dispatcher is authorized.
The narrow app-owned async read capability and separate credential classes remain;
authorization covers the entire archive, never per-tag ACLs.

## Compatibility and operation

Old tag-free configurations and old evidence formats remain supported. New tags,
metadata directories and operation kinds can be refused by older binaries despite
unchanged old schema versions. Compatibility must be observed with actual target
binaries and disposable fixtures. Rollback requires executor drain, preserved
metadata/control evidence, a reviewed backup/snapshot or validated compatible
layout, tag-free target-compatible config and validation with the target binary.
Never delete new state to force old startup. No automatic metadata cleanup or
production rollout follows from feature implementation.

## Client and command-line discovery

The base HTTP client provides typed `catalog_search`, `catalog_facets`,
`catalog_entry`, `catalog_variants` and `catalog_refresh` methods. Read methods
return the original strict response plus its validated independent catalog payload.
Paged search/facet/variant iterators enforce complete known totals, ordering,
unique rows, archive/policy/catalog/coverage identity, page and aggregate byte
bounds. The CLI assembles the complete walk before output; it never prints a
partial successful inventory. Single-page SDK calls expose the original cursor.
Refresh uses the existing submission and exact observation handles.

`hfcache search` and `hfcache tags` accept `--type`, `--query`, repeated `--tag`
(ALL), repeated `--any-tag` (ANY), `--tag-source`, `--scope`, `--revision-scope`,
`--format`, `--quantization`, `--quantization-method`, `--bits`,
`--max-variant-bytes`, and optional `--page-size`. Defaults match REST; tags lists
the tag facet after those filters. `catalog show TYPE:ID` reads bounded detail;
`catalog variants TYPE:ID` collects model variants. Both accept revision scope and
paired `--commit-sha`/`--publication-id`; variants also accepts page size.
`catalog refresh [TYPE:ID ...]` accepts revision scope (default retained) and
mutually exclusive `--tags-only`/`--technical-only`, with existing global key,
detach and observation-timeout options. There is no local archive fallback.

JSON preserves the first server Envelope's identity/timestamps and all evidence,
combining only the paged entries. Human output labels tag provenance, technical
coverage and representative variants, and escapes nonprintable data. Quiet mode
retains warnings/errors and uncertain operation handles. No archive policy or
mount, Hub credential or server/MCP/model runtime is needed on the client.

### Observed pre-feature compatibility

Disposable installed wheels from source `75d93a5` and recorded deployed application
source `4088994` were exercised separately. Both report package version 0.2.1;
source and artifact identity are required to distinguish them. This is offline
compatibility evidence, without a production switch or live NFS acceptance.

| Surface | Observed behavior of both targets |
| --- | --- |
| Tag-free configuration | Installed local validation succeeds |
| Explicit tags=[] or nonempty tags | Strict old configuration validation exits 10 |
| Original durable artifacts | All 17 old schema goldens are byte-identical and parse with installed old models |
| Optional metadata directory | An otherwise empty initialized layout passes the old initialization inspector; adding published/metadata makes that inspector report HFMNT014 and an unknown entry |
| Ordinary published inventory | Existing publications remain readable; the inspector result is not a universal daemon-startup refusal |
| New refresh receipt | Old strict client refuses its route; the old generic operation store reads/preserves the terminal receipt and exact Envelope |
| Queued refresh on old runner startup | Becomes interrupted without replay; existing completed result bytes remain unchanged |
| Original MCP interface | The old installed factory retains its nine-tool registry |

### Guarded rollback and backup

The [interface migration guide](web-ui/migration-and-rollback.md#compatibility-and-backups)
records the observed old-binary results for cards, curation, observations and
operation state. Review those limits alongside this backup procedure.

1. Follow the selected profile's [executor drain](deployment-centos-stream-10.md#upgrade-and-drain).
   Retain operation IDs/keys and scheduled handles, wait for actual API/private
   executor completion, and keep original locks and independent host guards.
2. Preserve the full installed configuration, historical tag snapshots, exact
   observation records, immutable evidence, both operation stores and scheduled
   handles in a reviewed coordinated backup/snapshot. Current config cannot
   recreate removed labels; atomic individual records do not promise one global
   observation timestamp. Preserve unsupported records and temporary evidence.
3. Stage a reviewed target-compatible tag-free configuration separately. Validate
   it with the actual target binary. Preserve the tagged original; removing a
   field from a reviewed compatibility copy is not permission to erase history.
4. Validate the target's archive and control-state behavior against the reviewed
   backup or compatible layout. Inventory readability, equal displayed versions
   or unchanged schema numbers do not establish full rollback compatibility.
   Keep a compatible observer for new receipt kinds. Never delete metadata or
   receipts to force an older tool to accept state.
5. Switch only through the separately authorized profile procedure. Recheck
   transport/auth, exact archive identity and preserved handles. Schedules and
   writers remain disabled until their separate operator prerequisites are met.

Prune/purge can leave inert observations and tag snapshots. They never restore
membership or verification confidence, and there is no automatic metadata garbage
collector. Backup/space planning must include this growth.

Catalog projections suppress registered secret literals and their casefolded
representations before predicates, facets and cursor identity. This includes
labels normalized to lowercase and technical identifiers normalized by case.
Opaque curation hashes remain withheld from read projections. Hidden-value
substitutions cannot become observable through counts or continuation identity;
this does not claim recognition of unregistered arbitrary secrets.

## Manual refresh readiness and recovery

The [job recovery contract](job-recovery.md) defines refresh admission
explanations and original-intent observation. It does not change extractor fields, publication bindings, budgets
or integrity confidence. Readiness GETs never refresh metadata. An explicit
writer-authorized refresh retains the 256-repository/512-publication limits and
shared extraction/write budgets. Current-publication backfill is an enumerated
bounded operator job, not automatic recovery or recurring browser work. No Hub
model-info enrichment, model execution, parameter counts or context-length
extraction is added.

## Indexed observations

The indexed read profile is a separately versioned view of previously validated
metadata. It lets readers browse while archive storage is slow or unavailable.
A result's last observation and coverage describe what the collector established;
`current_as_observed` never means the files were checked during this request.
Continue to use the [consumer verification workflow](consumers.md) before serving
or copying artifacts. Diagnostics and archive jobs retain live checks.

An indexed Refresh reads the latest selected catalog. Completed server commands
can prompt a background observation. Periodic reconciliation also discovers
changes without a notification. A capacity or verification estimate can retain an
older observation time while Library already reflects a newer inventory.

Legacy `/api/v1` reads still validate fresh authoritative metadata. Indexed
`/api/v2` reads must use SQL only, including Library, detail, files, cards, reports,
status, health and estimates. They never start refresh or fall back to v1. The
explicit read profile is selected on restart; matching client negotiation is
required before the indexed browser or MCP profile can be enabled.

One short transaction binds Library rows, requested facets, counts and scoped
coverage. Search retains literal Python Unicode casefold substring semantics;
technical predicates bind one eligible variant in one publication. Configured,
disabled, archived and unmanaged states and tag provenance remain independent.
Continuations bind normalized intent, target and catalog generation. An obsolete
generation refuses with a stale-cursor error; health heartbeats alone do not
invalidate catalog paging. File/dependency and report collections are separately
bounded pages preserving original evidence identity and digest.

A Library read returns a result page and any requested facet panels together.
Each facet counts distinct repositories under the same predicates. A panel's
total indicates whether more values can be fetched through the facet query.
Coverage describes the scoped candidate inventory across all pages, including
unknown technical metadata. Logical file sizes
describe manifest entries and may differ from physical storage use. The cached
verification estimate accounts for physical object identity where supported.

A coherent inventory reconciliation promotes a validated generation atomically.
Failed or over-budget inventory scans retain the selected catalog. A failed
supplemental domain preserves applicable prior observations and qualifies coverage
and freshness. Incomplete evidence cannot prove removal in its domain. Reports
retain their original identities independently of present repository membership.
Without a usable generation, indexed reads return an initializing or unavailable
failure.
A configured repository may have no publication, and an archived repository may
have no configuration. Unknown tag coverage differs from an observed empty label
set. Repair keeps the SHA and ordering generation while changing the exact
publication ID; it does not inherit prior verification. See the
[private index schema](schemas.md#19-local-read-index) for identity and evidence
boundaries. See [the exact API contract](api.md#indexed-read-profile),
[server ownership](server.md#indexed-read-profile) and
[design rationale](adr/decision-167.md).

## Target-qualified discovery

On a database-backed server, select read schema 3 to search all registered
targets. Each repository appears once. Its desired target comes from its
current Library version. Each observed placement identifies its own target,
archive UUID, exact publication, manifest digest and verification state. A
configured repository may have an empty placement list. A retained publication
can remain on a target after its desired destination changes.

Use `target_id` to scope observations and `desired_target_id` to filter current
Library intent. With an observed-target filter, a configured-only repository
has no observed placement on that target. An aggregate search without that
filter includes configured-only repositories when the scope is configured or
all. Technical filters must match the same eligible variant. Facets count a
repository once even when several targets hold matching variants.

The response lists each selected target's observation age, coverage and storage
status. Interrupted collection preserves the target's last selected catalog.
A registered target awaiting its first successful inventory has incomplete
coverage. Other observed targets remain readable. An exact lookup on stale or
incomplete evidence cannot establish absence. Paging binds the selected
generations and current Library membership within a single controller. The
original schema-2 profile continues to select the adopted archive.

For a copy, use the locator's export archive UUID and the stated published
subtree. The returned tree and manifest paths are relative to that subtree and
identify the same repository, SHA and publication instance. The mount and its
read-only access must be provisioned independently. See [consumer
verification](consumers.md).
