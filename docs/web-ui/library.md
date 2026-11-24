# Find models and datasets in the Library

Open **Library** at `/ui/library` on an explicitly selected database-authority
installation. **Saved Library** lists saved SQL configuration, without waiting
for Hub access, cached metadata, inventory collection or a browser-storage
record. Use the installation's public prefix when present. Check the
[interface release and selected profile](README.md) before use.

On a database-backed indexed installation with target-qualified reads enabled,
**Cached content** shows one row per model or dataset across the selected
storage targets. **Desired target** shows current saved placement intent.
The publication column shows the observed target, membership and integrity of
each listed copy. Expand a publication to see its archive UUID, paths relative
to the published export, and the link to inspect that exact target and
publication. The [storage resources](../api.md#storage-resource-profile)
contract describes deployment profiles and administrator capabilities.

## Read saved repositories and choose work

Each saved row shows its type/ID, saved version, requested revision, enabled
state and current saved tags. Models and datasets with the same ID are separate
identities. An entry can be saved before any revision has been archived; its
presence proves intent rather than downloaded bytes. A known empty saved tag
list is distinct from unknown historical labels.

Choose **Add repository**, or the row's **Edit model:namespace/name** or
**Edit dataset:namespace/name**, to open its complete resource form. **Save**
records the entry and starts no job. **Save and sync** saves then asks for a job
using that exact saved version. A row's **Sync model:namespace/name** or
**Sync dataset:namespace/name** requests its displayed version. The server
checks the version atomically; another writer's change can refuse admission
rather than silently execute different intent. Follow
[Save, conflict and lost-response guidance](configuration-and-tags.md#save-and-sync-with-database-authority).

**Refresh saved Library** reads a bounded page of 25 entries. **Next saved page**
and **Previous saved page** navigate live keyset pages, with at most 32 page
positions. Pages are not a frozen archive-wide snapshot. Concurrent edits can
change membership; refresh deliberately. An unavailable read is not an empty
Library. Removed identities are omitted from the list but keep their versioned
tombstone; an explicit identity read can open one for reviewed restoration.

Save or discard dirty input before editing a different entry. Removing or
disabling saved intent preserves archive publications and existing admitted
jobs. **Settings** saves product policy independently. Accepted Sync is followed
in **Jobs** at `/ui/jobs/<job-id>`; server history remains available after
reconnect or from another authenticated browser. A **Checking server state**
request retains its original identity; do not submit another request to find
out what happened.

## Understand destination and actual copies

A repository has one identity and one saved desired destination. Actual stored
copies are separate observations. Saving destination B does not move or delete
an existing A copy, and a successful Save does not prove B is reachable or has
any publication. The versioned REST placement read returns both facts; the
current browser does not yet present this target-aware view. Follow
[Storage targets](../storage-targets.md) for register/test/select/drain/disable
semantics and [the API](../api.md#desired-library-destination) for available
request fields and explicit capability limits.

This synthetic example follows the same `model:org/model` throughout. The final
row illustrates two observed copies of one revision, not a transfer performed by
the current resource-only package:

| State | Desired destination | Actual placements of this repository |
| --- | --- | --- |
| A already holds a publication | A | A's exact publication and consumer locator |
| Save changes destination to B | B | The same A publication and locator remain; B is desired only |
| Both destinations later have observed publications | B | Separate A and B target-qualified publications and locators |

The final row still represents one repository, with independent publication
identity, manifest evidence, observation time and availability for each placement.
Retain each copy's target/export and relative locator base when following the
[consumer verification procedure](../consumers.md). A name or default change cannot
reinterpret an old locator. A stale or unavailable observation is not proof that
its copy was deleted, and desired intent is not evidence that a new copy exists.

Accepted jobs retain their admitted destination and exact spec versions. If job A
was accepted before Save selects B, observing that original job or replaying its
same key still observes A. Current legacy intake refuses fresh nonoriginal or
mixed-target selections until the server advertises target-aware execution.
Provider validation, new-empty initialization and Sync are distinct operations;
registration and Save perform no storage or Hub I/O. The existing Add/Edit/Sync
instructions above apply to the supported original-target browser scope.

## Inspect cached content

Open **Cached content** at `/ui/library/cached` to search archived and observed
metadata. Its current-configuration observations can lag a successful SQL Save.
Saved intent, cached membership and physical publication evidence answer
different questions. The remaining search, filter, coverage and bookmark
sections describe this cached view. In an explicitly selected legacy profile,
that view remains the **Library** at `/ui/library`.

The cached-content view reads indexed catalog and inventory observations through the
authenticated HTTPS interface when the server selects the indexed profile.
Observation status and coverage qualify the displayed rows and counts. Opening
or refreshing the page performs a bounded metadata read. Check
[interface availability](README.md) before using an installed release.
[Repository details](repository-details.md) provide exact-publication evidence
and bounded README display. [Configuration and tag editing](configuration-and-tags.md)
is a separate explicit workflow; filtering never stages an edit. Use
[Jobs](operations.md) to follow server-owned work. Legacy submission forms remain
part of the explicitly selected legacy profile.

Search, repository type/scope, known matches and results lead Cached content.
**Filters and page size**, **Scope and coverage** and **Operator tags** use
labelled disclosures.
Open a disclosure with Enter or Space on its summary; closing it keeps its form
values and makes no request. A compact **Applied** summary describes the
submitted query even when technical filters are closed. Unsubmitted form edits
are marked separately; they do not describe the loaded result scope. **Clear
filters** resets both the query and form deliberately.

Hidden fields remain part of **Apply filters**. If a hidden value is invalid,
Apply opens its group and focuses the field or associated error so it can be
corrected. Closing a group returns keyboard focus to its summary when needed.
Changing disclosure state never changes bookmarks, selections or query meaning.

## Read observation status

**Index is starting** means initial background collection has no usable result
for this read yet. **Indexed data is unavailable** is a classified refusal.
Neither state establishes an empty archive. Use **Refresh library** to read
again when appropriate.

**Stale indexed data** keeps the last usable observations available. The visible
last-reconciled time describes their age. **Some metadata is incomplete** remains
visible even when there are zero known matches. Open **Observation details** for
individual observation times, coverage and controller/archive/target identities.

Refresh obtains another selected SQL snapshot. Background reconciliation updates
that snapshot independently. A read never requests a rebuild or submits a job.
The [legacy profile reference](#legacy-read-profile-reference) describes the
explicit compatibility mode.

## Choose the scope before searching

Open **Cached content** and select **All repositories**, **Models** or **Datasets**. A model and a
dataset can have the same repository ID; their types remain separate identities.
Choose the repository and publication scopes that answer your question:

| Scope | Included evidence |
| --- | --- |
| All repositories | The union of currently configured identities and authoritative archived identities, without duplicate rows for an identity. This is the cached-view default. |
| Configured | Current configuration entries, including disabled repositories and repositories with no publication yet. Configuration is intent, not proof that bytes exist. |
| Archived | Repositories retained by authoritative archive metadata, including unmanaged repositories removed from current configuration. A leftover tag snapshot alone cannot create a row. |
| Current publications | Technical predicates use each repository's authoritative current publication. This is the default publication scope. |
| Retained publications | Technical predicates can match any publication still retained by authoritative revision references. A match need not describe the current publication. |

In the indexed profile, these scopes describe the imported configuration and
publication membership at the displayed observation time.

Configured, enabled and archived are independent facts. A configured disabled
repository may already be archived; an unpublished configured repository has no
retained publication; an unmanaged archived repository has no current enabled
setting. Selecting a scope neither enables synchronization nor changes retention.

## Search IDs and operator tags

Enter text in **Find repositories**. Search is a case-insensitive, literal
substring of repository IDs and the eligible operator tags. It is not a regular
expression, README full-text search, an upstream tag search or a Hub lookup.
Whitespace remains literal; the browser does not silently trim or reinterpret
your text. Search is bounded to 256 Unicode code points, and the server retains
its authoritative case-folding rules. Invalid Unicode, control characters and
directional override/isolate controls are visibly refused.

Changing between **All repositories**, **Models** and **Datasets** keeps the text
currently entered in **Find repositories**, including text still waiting for the
search debounce. Clearing that text before changing type removes the search
predicate.

Exact tag filters use the shared configuration normalizer: trim outer ASCII
spaces, lowercase ASCII letters, sort and deduplicate. At most 64 raw tag values
are accepted, each at most 128 raw characters; canonical tags use
`[a-z0-9][a-z0-9._:/-]{0,63}`. Colons and slashes are ordinary label characters,
without hierarchy or wildcard meaning. Never enter credentials in search or tags.

- **Require all tags** requires every selected tag.
- **Match any tags** requires at least one selected tag.
- When both sets are supplied, both conditions apply. Other filters also combine
  with AND; matching a tag cannot bypass a technical predicate.

For example, the synthetic labels `team:research`, `task:chat` and `task:vision`
can express “all of `team:research`, and any of `task:chat` or `task:vision`.”
Enter each group as comma-separated tags, then choose **Apply filters**.
**Clear filters** resets the filters. **Refresh library** obtains a fresh read
of the selected index generation and its qualified row/facet evidence. These names illustrate grammar only; they are not records or
counts from an installed archive.

Current configuration supplies tags for configured repositories, including a
known empty list and disabled entries. **Last observed** labels come only from
an actual prior writer snapshot for an unmanaged retained repository. Their
timestamp is historical, not proof of the current configuration. **Unknown**
means no authoritative label source is available; an empty display is not proof
that the repository never had tags.

The default tag source includes current tags or last-observed tags as appropriate.
Current-only filtering excludes historical labels from tag predicates, search
text and tag facets. It does not turn a historical observation into current
curation or remove its provenance. Tags grant no access and prove no integrity.

Use **Edit tags** on a configured repository's detail page to open its current
SQL resource in Library. The form reads that resource; cached tag observations
are not form values. For an unmanaged repository, historical tags remain
read-only; **Reconfigure repository** opens the identity for an explicit complete
entry. Review current saved intent or the versioned tombstone before Save.
Disabling or removing configuration does not remove archived rows. A later
cached read reflects imported tags after reconciliation; earlier writer-observed
snapshots retain their original provenance. In the legacy profile, these actions
instead open Administration's managed editor: read installed configuration and
choose **Edit requested repository**. That path retains its exact-base preview
and protected-application requirements.

## Combine technical filters

Format applies to both types. Quantization scheme, quantization method, bits and
maximum logical variant bytes apply only to models. Selecting **Datasets**
deliberately clears those model-only predicates and announces the change; it
does not send an invalid dataset query. Dataset formats remain static observed
declarations, without inferred row counts, physical splits or model fields.
With no explicit repository type, a model-only predicate selects models rather
than applying model fields to datasets.

All model technical predicates must match **one supported complete primary
variant in one publication**. A format on one variant cannot combine with bits
or a quantization scheme from another. Adapter, projector, auxiliary, incomplete
and unknown variants do not become positive primary-model matches. An eligible
variant describes retained content, not a fresh hash check or hardware suitability.

GGUF and safetensors are formats; quantization method and scheme are separate
facts. Bits must be an integer from 1 through 64. A maximum size is a nonnegative
logical byte count, represented exactly; unsupported large integers refuse
rather than round. A syntactically valid but unknown filter identifier produces
zero known matches, without inventing a supported-value list or a GPU-fit claim.

The table can show one deterministic representative of the eligible matching
variants and their known count. That representative is not a complete variants
listing and, with retained scope, need not be the current publication. Current
publication inventory and exact qualified variant evidence stay separately
attributed when they differ.

## Read counts, sizes and coverage together

**Known matching repositories** counts matches across the selected query, not
just the loaded page. Coverage describes the candidate repository/publication
scope before search and technical predicates narrow it. Loaded rows describe
only the current page. Do not use one of these counts as another's denominator.

The coverage disclosure distinguishes usable, partial, unsupported, failed and
missing observations. Its collapsed state retains a visible incomplete-coverage
warning, including zero known matches. Unknown tag coverage is separate. Zero known matches under
incomplete coverage is not proof of absence; inspect the visible coverage and
`HFWRN011` warning. Even 0 publications / 0 usable observations does not mean 100%
technical coverage. Unavailable, malformed or refused reads never become a
successful empty table.

The indexed cached view returns rows, requested facets and scoped coverage from one
SQL snapshot. Current and representative publication facts join by repository
type/ID and exact SHA/publication pair. A retained representative can differ from
current. Its logical bytes and verification evidence stay attached to its own
pair. Missing or withheld row facts remain unknown. The observation qualifies
these imported facts without certifying current physical storage.

File and variant sizes are logical sizes from declared metadata. They are not
physical disk usage, space savings, transfer requirements, RAM or GPU memory.
Hardlinks can make sums of logical sizes count shared storage repeatedly. The
cached view does not invent archive-wide disk usage or global active-job totals from
one loaded page or browser recovery registry.

## Filter observed copies or saved destinations

Open **Filters and page size** to enter an **Observed target** or a **Desired
target**, then choose **Apply filters**. The first scopes publication evidence
to one target. The second matches configured placement intent and can show
a repository before that destination has a copy. Both filters can be used
together. Blank fields leave their respective scope open. Target filters
are saved in the Library fragment as `target_id` and `desired_target_id`.

Open **Storage target observations** for each selected target's archive UUID,
last inventory observation and its age, reconciliation time, storage
observation and coverage. A stale target can contribute last-known copies.
Incomplete coverage leaves missing copies unknown. An installation with the
older indexed profile continues to show original-target indexed reads and
does not expose these filters.

## Page and bookmark a bounded read

Choose 25, 50 or 100 in **Rows per page**. The interface requests bounded pages
rather than silently collecting every match. Facet counts describe distinct matching
repositories for each value under the full current query; they do not count
shards or unrelated variants. Facet lists show their loaded extent separately
from their total values. Use **Load more tags** when more tag facet values are
available. Each action replaces the displayed facet page rather than building an unlimited
combined list.

Initial loads, **Next page**, **Previous page**, changed filters/page size and
**Refresh library** each use one composed indexed Library request. Its rows and
requested facet panels share the same catalog generation and coverage. A manually
loaded tag page retains its extent only while that scope remains compatible.

**Load more tags** explicitly reads a bounded dedicated facet page. Its first
continuation can need two reads to establish the facet cursor, with subsequent
continuations using one. The interface checks its observation and catalog scope
before displaying it. These controls never collect every facet value in the
background.

Changing filters or page size resets affected continuations. A stale cursor can
follow a tag-only edit even when the operational configuration fingerprint is
unchanged. The old page chain is discarded, with one automatic restart from the
first page per refresh attempt and a visible explanation. A second stale response
remains failed. At most 32 main-page positions are retained; reaching that page
limit is explicit. Repeated drift or exhausted query/read/retention limits remains an explicit
refusal. Narrow the intended type, scope or predicates when needed.

Filters are stored in a bounded URL fragment after `#`, because the existing
authenticated shell does not accept query strings. For example, this synthetic
bookmark selects configured models whose ID or eligible tags contain `owned`:

```text
https://archive.example/ui/library/cached#type=model&scope=configured&q=owned
```

Use the deployed public prefix when present. A legacy-profile catalog bookmark
uses `/ui/library#...` instead. The fragment remains in the browser;
actual catalog API requests retain their normal supported query parameters.
Fragments and their encoded API queries each fit 8 KiB. Unknown, duplicated
scalar, malformed or oversized filter fields are visibly refused. Only tag-all
and tag-any fields may repeat. Continuation cursors are temporary page state and
are refused in filter fragments, rather than treated as durable bookmark
identity. Back/forward or reloading a valid filter bookmark repeats reads only.

If the connection, authentication or API instance changes, follow
[reconnect guidance](operations.md#reconnect-without-replay). Superseded requests
and private session data are invalidated; old counts must not appear current
after a failed refresh. For classified errors, incomplete zero results or stale
pages, see [Library troubleshooting](troubleshooting.md#library-search-and-pages).

## Legacy read profile reference

An explicitly selected legacy server profile uses the existing v1 local-metadata
reads. Catalog, facets and inventory/status/revision enrichment are independent
reads with exact-publication joins. A compatible nonempty page uses at most four
GETs and reuses qualified facet evidence. Initial loads, filter changes and
explicit Refresh can use eight. Matching authority, filters, page size, catalog
identity and whole scoped coverage are required for that reuse. Row facts are
not a global atomic snapshot in this profile.

The legacy source scan and response/retention bounds still apply. Independent
bounded row pages can leave enrichment unknown, and a smaller rendered page does
not remove every whole-scope source budget. Profile transitions require an
explicit interface reload. [Indexed API contract](../api.md#indexed-read-profile).
