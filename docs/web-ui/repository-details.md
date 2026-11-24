# Inspect an exact model or dataset publication

Repository details read last-observed indexed metadata through the
authenticated HTTPS interface when the server selects the indexed profile. Check [interface availability](README.md) before
using an installed release. These reads do not contact the Hub, refresh metadata,
transfer payload files or submit a job. The bounded [README view](readme-cards.md)
is available for captured cards. With database authority selected, **Cached
content** opens these archive reads, **Library** edits current SQL configuration,
and [Jobs](operations.md#choose-a-job-and-its-effects) follows durable work. The
legacy managed-configuration and job forms remain compatibility workflows only.
Opening repository details saves no configuration and submits no job.

## Open a repository and pin its publication

Follow a repository detail link from [Cached content](library.md) with database
authority selected, or from the archive Library in a legacy deployment. Model and dataset
identities remain distinct even when their repository IDs match. The stable route
is `/ui/repositories/model/namespace/name` or its `dataset` equivalent, with the
installation's public prefix when present.

Opening without an exact selection reads the current reference separately, then
pins publication panels to its full commit SHA and publication ID. The address
retains that pair in a bounded fragment, for example this synthetic bookmark:

```text
https://archive.example/ui/repositories/model/owned/example#commit_sha=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa&publication_id=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb&tab=overview
```

The identifiers illustrate syntax, not an existing publication. Both identity
fields must be present or both omitted. The optional tab is `overview`, `details`,
`files`, `revisions`, `integrity` or `activity`. Fragments fit8192UTF-8 bytes;
unknown or repeated fields, malformed identifiers and a half-specified pair
refuse visibly. Shell query strings are not supported. The address cannot select
a server, arbitrary file or API endpoint.

A link from a target-qualified Library placement adds `target_id` to the
fragment. For example, append `&target_id=research-nfs` to inspect the pair
on that target. The browser keeps the target when switching tabs, selecting
another publication from **Revisions**, or explicitly selecting current.
**Publication locator** shows the target, archive UUID, paths relative to
the published export, and immutable publication and manifest identity.
Bookmarks without a target continue to read the adopted original archive.
An explicit target link needs a server that offers target-qualified reads.

Use **Revisions** to select an exact retained publication. The selected full SHA,
publication ID and generation identify the evidence shown by publication panels.
The original-target read profile validates a selected retained pair against
its full-SHA reference. The target-qualified profile validates the exact pair
and target against the published manifest header and locator. An older
manifest/tree can remain preserved after repair; its existence alone does not
restore retained membership or authorize a new selected-publication view.
A repair can create a new publication at the same SHA. A newer current reference
does not change an existing selection; ordinary refresh stays pinned. Select current explicitly when that is
your intent with **Select current publication**. **Copy commit SHA** and
**Copy publication ID** retain the full identifiers. Reloading or revisiting an exact bookmark keeps that publication
instead of substituting whatever is current now.

Leaving details stops its local reads and releases the displayed evidence.
The bookmark still identifies the selected pair and tab. Returning reads that
selection afresh and rechecks retained membership before showing publication
data; a preserved manifest alone does not prove that publication is still retained.
Original operation handles and accepted jobs remain independent of this view.

An unpublished configured repository has no current publication. Its Library
configuration and tag facts do not manufacture one. An explicitly selected pruned, purged or
repaired-away publication is unavailable. Keep its original identifiers when
investigating; do not replace them with latest merely to make the page load.

## Read each tab as a different evidence class

| Tab                           | Evidence and limits                                                                                                                                                                                                                                                                                                                   |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Overview                      | Repository/configuration facts, current or last-observed operator tags, attributed technical declarations, selected publication identity and available card/manifest provenance. The [README view](readme-cards.md#read-a-card-in-repository-details) distinguishes Rendered README, Sanitized source and non-present capture states. |
| Variants, for models          | Exposed format/encoding, role, method/scheme/bits/group size, member paths and logical bytes, completeness, evidence and diagnostics. A detail listing is broader than the Library's positive primary-variant match.                                                                                                                  |
| Dataset details, for datasets | Static observed configs, splits, features and formats. These are declarations, without dataset loading, inferred row counts or model/GPU fields.                                                                                                                                                                                      |
| Files & manifest              | Bounded file metadata, declared size/SHA256/provenance, exact manifest identity and labelled consumer locators. It is not an HTTP payload browser.                                                                                                                                                                                    |
| Revisions                     | Bounded authoritative retained-publication inventory. Current and selected publications are separate; loaded rows need not exhaust retained history.                                                                                                                                                                                  |
| Integrity                     | Existing verification evidence for the exact selected publication, separate from ingestion checks, technical observations and API readiness.                                                                                                                                                                                          |
| Activity                      | Explicitly loaded archive history and selected reports, with their extent and identity. It is not a complete repository audit or proof that unlisted work never happened.                                                                                                                                                             |

Changing tabs or publication invalidates superseded requests. A response for the
previous selection cannot supply a new selection's variants, card metadata,
manifest, sizes or integrity. Indexed panels retain one observation scope and
catalog generation across the displayed chain. A changed scope or contradictory
immutable header is withheld, with an explained fresh read when appropriate.

Use **Load more variants**, **Load more revisions** or **Load more runs** only
when you want the next bounded collection page. **Inspect report** reads a
bounded page of the selected report from the currently loaded run IDs. Collection pages
contain at most25 rows and replace the previous page; each walk has at most32
positions. A stale cursor resets once, then remains an explicit refusal if it
drifts again. Loaded extent stays visible; these controls do not silently fetch
all history or submit work.

**Index is starting** and **Indexed data is unavailable** retain their explicit
read states. **Stale indexed data** can keep exact last-known publication evidence
usable during an archive outage. Its last-reconciled time stays visible. Open
**Observation details** for individual times and scope. Incomplete metadata never
establishes that a publication or history is absent.

## Keep provenance and unknown values visible

Task, language, license, base-model and upstream-tag values are attributed
declarations. Their source path/digest, extraction version and observation time
describe how the metadata was obtained; they do not establish a fresh Hub state
or legal interpretation. Operator tags have their own current, last-observed or
unknown source. Known empty current tags override historical snapshots.

Open **Publication provenance** for the stored upstream endpoint, observation,
download and ingestion-check timestamps, and publishing application/Python/Hub
client versions. Those are publication-time facts, separate from the technical
extractor's observation and current offline verification.

**Dataset details** lists **Observed dataset formats** explicitly as well as
source-attributed configuration, split and feature declarations. A missing format
observation stays **Not observed**; it is not inferred from unrelated model data.

Model role and completeness are substantive. Adapters, projectors, auxiliary and
incomplete or unknown variants do not become positive complete-primary matches.
Names and filenames cannot establish parameter count, context length, loadability,
memory requirements or GPU suitability. Dataset fields remain static declarations;
a filename or split label does not establish a row count or executable loader.

Missing observations, unsupported extraction, failed reads and corrupt metadata
are different states. Zero declared bytes or files is not interchangeable with
unknown. Incomplete coverage stays visible, including zero known matches. A
supplemental panel can be unavailable while authoritative manifest or revision
inventory remains useful; do not rebuild or refresh automatically to hide that
distinction.

The **Metadata coverage** panel reports the selected scope's publication and
usable/partial/unsupported/failed/missing observation counts, plus known and
unknown tag sources. Its complete/incomplete statement qualifies metadata only;
it does not certify archived payloads. If the supplemental read fails, coverage
is unavailable rather than replaced with zero counts.

## Inspect files within the read budget

The indexed profile reads an exact manifest header with its original source
SHA256. Open **Files & manifest** for file entries, or **Overview** →
**Declared dependencies** for dependency entries. Use **Load more files** or
**Load more dependencies** for the next bounded collection page for that same
full SHA/publication ID. Each collection page retains the original header,
source digest and total entry count. A changed header or observation scope
refuses the join.

Each next-page action reads at most25 entries and replaces the displayed page.
The visible positions and total distinguish the loaded extent from the whole
manifest. Each walk retains at most32 page positions. A stale continuation has
one explained restart, with repeated drift remaining a refusal. Scrolling the
loaded table performs no extra read. The [legacy profile reference](#legacy-read-profile-reference)
describes its whole-manifest/local-window behavior.

The **File number** control selects within the currently loaded page. Choose
**Inspect metadata** to focus one file's complete path and metadata below
the table. Open **Hashes and provenance** for its exact evidence; **Return to
selected file** restores the table control. Long paths are shortened visually
only in the table and remain complete in selected metadata. Choosing another
publication resets this window and selection. No scrolling, jump or inspection
fetches a file payload or changes archive data.

Preserve the displayed total and loaded extent. An oversized artifact,
unsafe integer or exhausted read/parse budget refuses explicitly instead of
rounding a size, silently truncating a manifest or showing an empty success.
The shared session retains bounded encoded evidence; a panel can refuse even
when the backend can produce a larger artifact.
The response envelope and JSON escaping count toward the browser's byte limit;
a durable manifest file's size alone does not establish that its response fits.

File and variant counts and sizes are logical metadata, not physical disk usage,
deduplication savings, transfer requirements or hardware memory. Read file paths
as text. There is no raw weight/data download link or arbitrary path endpoint.

## Copy a locator with its labelled base

Before copying, confirm the selected type, ID, full SHA and publication ID.
Keep the generation and exact manifest evidence alongside the locator.
Use **Copy archive-relative tree** or **Copy published-relative tree** according
to the base you need; the labels are part of the locator's meaning.

- Reference `tree` and `manifest` locators are relative to the consumer's
  `published/` mount.
- The durable manifest `tree` and card `manifest_path` are relative to the archive
  root. They are not relative to the manifest's parent or an HTTP URL.
- The browser does not know your local consumer mount point. A copied locator
  is metadata, not a filesystem path guaranteed to exist on your workstation.

The indexed manifest-file digest comes from the exact imported manifest header
projection. It remains available independently of README capture. It identifies
the original source artifact, without hashing HTTP or browser-reformatted JSON.
Card provenance retains its separate source-copy and presentation identities.

To copy the selected publication, save the complete target-qualified locator
and use the provisioned published mount for its archive UUID. The copy helper
checks the manifest digest and verifies every path, file size and SHA-256.
You can also select a repository's current revision by name.
See [Copy an exact placement](../consumers.md#copy-an-exact-placement).

## Interpret integrity and history conservatively

With database authority selected, **Edit tags** opens the current SQL Library
resource for that repository. Review its fresh saved version, make the intended
change and choose **Save** or **Save and sync** as separate deliberate actions.
The selected publication or catalog row is not a replacement configuration
snapshot; a version conflict preserves the draft for comparison. This edits
current operator intent even when an older publication is selected, without
changing an immutable manifest or selected tree. **Reconfigure repository** uses
the same Library editor for revision, enabled state, tags and dependencies.
Unmanaged **Last observed** tags remain read-only. Removing or disabling an entry
preserves archived publications. See [configuration and tags](configuration-and-tags.md).

In a legacy compatibility deployment, **Edit tags** instead opens the managed
configuration draft in Administration. Read installed configuration explicitly
if needed, then choose **Edit requested repository**. The catalog row does not
automatically prefill that draft. The legacy validation/preview/application
pipeline and its protected outcome rules remain required; this older workflow
is closed after database selection. Neither mode treats a detail link as Save,
Apply, Sync or permission to initialize an archive.

Ingestion verification in an immutable manifest describes its publication-time
checks. Offline verification state comes from existing exact-publication
verification evidence. A newer current publication's state cannot establish the
selected older publication's integrity. Missing or corrupt derived verification
confidence remains unverified or unavailable; inventory does not authorize
rebuilding it.

Technical completeness, an available README, its source-copy digest and a healthy
API do not mean a publication has just been verified. Reports can describe older
policy and archive state. A finding without an exact publication identity remains
repository/reference evidence rather than a finding about the selected tree.

Activity loads bounded archive history and reports explicitly. Report absence,
unreadable history or a partially loaded page is not proof of nonexecution.
Observing history submits no job and cannot cancel accepted work. Use
[Advanced history](operations.md#keep-the-original-handle) for a retained legacy
key or operation ID. Follow a database job by its public ID in
[Jobs](operations.md); normal UI admission is guarded Sync from Library, with
cooperative Cancel and failed-item Retry on applicable jobs. A readable old
verification or refresh report does not enable a new legacy effect.
Within a selected report, qualified repository entries match the selected type,
ID, SHA, publication ID and generation. Indexed report pages retain the original
source name/digest, report header, collection and total. **Load more report entries**
loads another bounded page within the32-position limit. A changed original header
or source identity refuses the walk. A newer publication cannot inherit a
predecessor's report entry.

For a vanished publication, refused artifact, unavailable supplemental panel or
changed session, see [detail troubleshooting](troubleshooting.md#repository-details).

## Legacy read profile reference

The read profile is separate from configuration/job authority: selecting legacy
reads does not return a selected SQL owner to TOML or reopen old write routes.
The explicitly selected legacy read profile combines independent v1 metadata reads
and retains their source-read limits. Its manifest response is a complete bounded
artifact. File table `limit` or `cursor` parameters do not reduce that source
read. Up to100 files use local25-row pages; larger manifests use the existing
virtualized table with Arrow/Page/Home/End controls and **File number** jumps.
These local windows, scrolling and inspection do not reread or transfer payloads.
The exact manifest-file digest in this mode requires available card-read
provenance, including `not_captured`; it stays unavailable if that read refuses.

A profile change requires an explicit interface reload. Preserve original
operation handles while following the [read-result guidance](troubleshooting.md#read-results).
