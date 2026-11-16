# Storage targets

A storage target is a named destination for complete archived model and dataset
revisions. A Library entry has one desired destination and can have actual copies
on several targets. Changing the destination saves intent; it never moves or
deletes a copy. A subsequent Sync populates the selected destination. Each target
has its own coherent [archive layout and exports](storage-requirements.md).

Implementation status: the opt-in database resource profile exposes versioned
registration, lifecycle/default edits, Library destinations and exact job-storage
observations under `/api/v3`. Registration records an approved binding and starts
as Unchecked. Provider validation, new-target execution and browser selection are
not available in this resource profile; its capability response reports that
explicitly. The workflows below describe the complete target-aware contract.
Installations exposing only schema-1 commands and schema-2 indexed reads support
the original target only; they must refuse unsupported target-aware operations.
Do not use a legacy root/configuration edit to emulate destination selection.

The original archive is adopted automatically by the checked SQL migration, with
its original root and UUID retained and no archive filesystem access. Its initial
spec is **adopted-unbound**, not a guessed NFS binding or a Ready observation.
An administrator may bind it once to the protected policy's original binding,
after accepted work drains. That creates immutable spec2 while retaining spec1
and historical job meaning. Other registered bindings are immutable.

The supported predecessor has one legacy target, the original `default` identity.
If its SQL target registry contains another ID, migration stops and retains the
old graph for explicit reconciliation. Those rows may refer to real historical
copies; they must not be discarded or silently omitted from the new registry.
Ordinary unselected catalog generations belonging to the original target remain
valid historical observations and are preserved. They are not current actual
placements unless selected membership establishes that fact.

## Use the database resource profile

Enable `[storage_targets] profile = "database"` in the restart-only server
configuration with selected database authority and indexed reads. Registration
also requires an absolute `policy_file` naming the protected root-owned provider
allowlist. The policy must approve client server/export, mount options, a fixed
managed mount base and capacity-domain identity; ordinary HTTP administrators
cannot edit those host authorities. See [configuration](configuration.md) and
the [v3 resource reference](api.md). Enabling the profile does not grant HTTP
workers mount authority.

Read `GET /api/v3/storage-targets/profile`, then
`GET /api/v3/storage-targets` for approved bindings, the current enabled default
and optimistic versions. Register with `POST /api/v3/storage-targets` using
`name`, `binding_id` and `expected_archive_id`; record the returned target ID.
Use `POST /api/v3/storage-targets/{target_id}/edit` with `expected_version`,
`name` and `desired_state` for a rename or lifecycle change. Select a default
with `POST /api/v3/storage-targets/default` using the observed default version,
target ID and exact target resource version. Conflicts require a fresh read and
review; never silently overwrite a concurrent edit.

Read or Save target-aware Library entries through `/api/v3/library`. Save carries
both the entry's expected version and the selected target's expected resource
version. Legacy `/api/v2/library` calls refuse entries whose destination they
cannot represent. A new legacy v1 job stays original-target pinned, regardless
of the selected default; current schema1 admission refuses nonoriginal or mixed
destinations explicitly. Observe its exact immutable spec at
`GET /api/v3/jobs/{job_id}/storage`. These resource requests work from local SQL
while payload storage is unavailable and cause no mount or data movement.

## Register and test a destination

An administrator registers an **existing approved NFS share**, supplies its expected
archive UUID and a friendly name, then requests validation. Saving registration is
a short local database transaction. It neither mounts storage nor initializes an
archive. The protected provider policy must already approve the exact client
server/export and mount options. A NAS dataset path is not proof of client export
syntax or access. Registering a share cannot create datasets or alter NAS exports.

Validation runs asynchronously outside HTTP workers. Checking, Ready and
Unavailable describe observations, with their times and errors; they do not
replace desired state. The provider proves the actual NFS binding, sentinel,
same-filesystem layout, hardlinks and atomic rename required by the selected
publication mode. An absent mount, wrong UUID, aliased/overlapping root or
unsupported semantics refuses use. There is no local-directory or automatic
copy-mode fallback. A copied sentinel on the wrong export is insufficient.

Existing nonempty archives require exact adoption with unchanged sentinel,
payloads, manifests and publication identities. Initialization is a separate,
explicit action for a genuinely new empty owned root under the existing
[initialization rules](cli.md#archive-init). A missing sentinel never authorizes
initialization. Unknown content must remain untouched. Record fixture ownership
and capacity limits before test writes, and clean only inventoried owned fixtures.

## Select a Library destination

Select an enabled destination when adding or editing a Library entry, then Save.
Save works while storage is unavailable. Sync separately admits immutable work
against that entry version and exact destination specification. Readiness is
checked again before effects; a previous successful test is not permission to
write. Existing copies remain visible with their own target, immutable publication
identity, observation time and consumer locator.

The Library has one repository identity across placements. For example, changing
`org/model` from A to B leaves A's copy intact. Before Sync, B is desired but has
no new actual copy; after successful Sync, both copies can be shown. Default
changes affect new explicit selections only. They never retarget a saved entry,
accepted job, retry or legacy client. Target names are presentation, never paths.

## Disable or retire a destination

Request drain first. Draining prevents new admissions and scheduling while
accepted work keeps its frozen destination. Disable requires all accepted work
and provider operations drained, exact effects reconciled and executors proven
stopped. Retirement follows disable and is irreversible; it preserves the target
identity and referenced records. No disable/retire operation deletes payloads,
publications or consumer locators. Unmount is a separately checked provider
operation, never permitted beneath an executor or uncertain accepted work.

For this metadata transition, stopped accepted work means its command and sole
producer returned/joined and the native terminal outcome retains that exact proof.
An idle long-lived worker process can remain available for other work. Unknown,
lost or blocked attempts remain pending and prevent disable. This SQL witness
does not authorize an unmount: the provider must separately establish that its
exact effecting cohort and companion lease have stopped.

A timeout can report overdue work but cannot prove hard-mounted NFS I/O stopped.
Do not force/lazy-unmount, steal ownership or reuse the execution slot on that
basis. One target's outage marks its observations unavailable or stale while
unrelated indexed reads and local database edits remain usable.

## Identity and compatibility

| Identity | Meaning |
| --- | --- |
| Controller ID | Local SQL authority; independent of storage UUIDs |
| Target ID | Stable resource ID; original adopted target retains `default` |
| Expected archive UUID | Existing sentinel identity; unique across registered targets |
| Resource version | Optimistic concurrency for name and desired lifecycle edits |
| Spec version | Immutable binding/provider/capacity specification frozen into work |
| Default target | One enabled target used by new explicit selections; separate from ID `default` |
| Desired placement | Versioned Library intent, independent of actual copies |
| Actual placement | Target-qualified publication/evidence; never inferred from desired state |
| Observed health | Time-qualified provider/collector result, never write authority |

Legacy v1 operations, saved client UUID pins, schema-2 single-target reads,
historical job intents and unqualified bookmarks stay pinned to the original
adopted target. Unsupported or ambiguous scope must refuse, never follow a changed
default. Multi-target requests require a negotiated versioned contract. A job owns
one exact target snapshot; a mixed-destination selection must receive a classified
refusal until atomic grouped admission is supported. No loop may partially admit
an apparently single request. Retries preserve the original target/spec and all
relevant policy versions, including capacity policy and the protected provider
policy version/digest. Effective NFS options may include normal kernel defaults;
provider checks enforce the approved required/forbidden profile rather than exact
string equality with the requested option list.

Adoption retains the original root and UUID, controller compatibility anchor,
relative artifact paths and historical publication IDs without rewriting bytes.
SQL migrations append to accepted checksummed history. A selected authority
upgrade must requalify its protected schema marker through a drained maintenance
transition; opening a newer binary cannot bypass the selection barrier.

[Database backups](database-authority.md) include target specs, placements and
accepted work, but not NFS bytes, mounts, provider host authority or NAS settings.
Restore reviews each effect against its original target binding. Unavailable or
mismatched evidence holds that work for reconciliation; another target cannot
stand in for it. After target-aware state exists, an older single-root writer
requires explicit compatibility/export assessment and must fail closed otherwise.
Disabling targets or choosing the original default does not make downgrade safe.

## Provider and trust boundary

The unprivileged API may save approved definitions and enqueue typed requests.
A separate constrained provider owns host mount effects. Its protected policy
maps approved server/export and option sets to deterministic managed mountpoints;
requests contain IDs/spec versions, never shell text, executables, credentials or
user-selected host paths. Preserve native/rootless role confinement, protected
bootstrap, original guards and the one global archive mutation lock. The existing
host-administration helper gains no mount authority.

Revalidate actual mount type/source/root, expected UUID and required link/rename
semantics at realization and before mutation. Protect mountpoint ancestors;
reject duplicate UUIDs, overlapping roots and physical aliases even when source
spellings differ. Capacity-domain identity resolves through protected policy, never a caller label
that invents independent capacity. Record it separately: two exports on one
NAS need not provide independent capacity. Do not sum them as independent free
space. No cross-target hardlinks, implicit movement, replication or increased
execution concurrency is introduced.

Target selection is not an ACL. REST/browser/MCP retain whole-Library metadata
trust; MCP retains exactly fourteen read-only tools. Each consumer must be entitled
to its target's entire server-enforced read-only published export, including any
restricted repositories. [Consumer copying](consumers.md) always pairs the selected
target/export with exact immutable publication evidence and relative locator base.
