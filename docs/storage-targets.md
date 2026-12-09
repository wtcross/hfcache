# Storage targets

A storage target is a named destination for complete archived model and dataset
revisions. A Library entry has one desired destination and can have actual copies
on several targets. Changing the destination saves intent and preserves every
existing copy. Each target has its own coherent
[archive layout and exports](storage-requirements.md).

## Use an existing share

The NAS administrator provisions the NFS export. On the enrolled native
writer, the host operator approves its binding. For this browser workflow,
you need the share's expected archive UUID, configuration-read and
configuration-write permissions to register the target and save a Library
entry, and job permission to Sync.
The selected provider and target workers must be available for the storage
test and Sync respectively. A stock rootless writer on schema 18 retains its
original archive and [stock enrollment procedure](stock-rootless-registration.md#enroll-and-observe).
Its [selected schema 19 upgrade](containers.md#stopped-selected-stock-upgrade)
is a separate operator action and keeps target execution paused. See the
[profile settings](configuration.md#storage-resource-profile) for these deployment choices.

1. In **Administration → Storage targets**, open **Register approved share**,
   select the binding, enter a name and the expected UUID, and choose
   **Register storage target**. The new target shows **Unchecked**.
2. Choose **Test/Adopt**. Follow the provider operation and check the target's
   **Storage status** and **Observed at** time. If the outcome is uncertain,
   retain the original operation and [check the provider observation](#register-and-test-a-destination).
3. In **Library**, choose **Add repository** or edit a saved entry. Set its
   **Storage destination** and choose **Save**. New entries start with the
   enabled default. Select **Sync** for the saved entry when ready and follow
   its job in [Jobs](web-ui/operations.md#choose-a-job-and-its-effects).
4. Expand **Actual copies** on the entry. Choose **Inspect publication** on
   the intended target and [copy its exact publication](consumers.md#copy-an-exact-placement)
   from that archive's read-only published export.
5. When withdrawing a destination, return to **Storage targets**. If it is
   the default, choose **Make default** on another enabled target first.
   Choose **Drain**, follow accepted work to completion, then **Disable**
   after the [drain checks](#disable-or-retire-a-destination) succeed.
   Existing publications retain their locators.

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

To run work on a saved destination, submit its selectors to
`POST /api/v3/jobs/syncs` using the target-aware request. A single job's
entries must share one saved target. For a specific published copy, submit
its target ID, immutable revision and publication ID to
`POST /api/v3/jobs/verifications`. Check the acceptance's `storage` field
before following progress. The native worker verifies the mounted NFS source,
physical filesystem identity and archive sentinel while it owns the original
global archive lock. A missing or replaced mount stops the operation. See the
[job request and response formats](api.md#target-aware-durable-job-requests).

The storage profile reports support for all three job commands in
`target_aware_execution_available`. The stock rootless registration
profile keeps execution paused after a schema19 upgrade. Its original
publications retain their IDs and consumer paths.
To run jobs on additional targets, an enrolled native installation needs
both the provider and dedicated execution roles.
[Install the native target workers](jobs.md#render-the-optional-centos-service-fragments).

## Register and test a destination

Choose an approved binding from `GET /api/v3/storage-targets`. Register the
**existing approved NFS share** with its expected archive UUID and a friendly
name. Read the new target at `GET /api/v3/storage-targets/{target_id}`. Its
`unchecked` health records the absence of a successful storage observation.
Registration is a short local SQL transaction. The protected provider policy must
already approve the exact client server/export and mount options. Verify client
export syntax and access independently of the NAS dataset path.

Check `provider_operations_available` in the profile before requesting a test.
When available on a qualified installation, use `realize` to establish and test
the managed mount, or `validate` to recheck an existing bound mount. Supply the
target's current resource and spec versions and follow the returned operation
`Location` to its terminal observation. Then read the target again for its
observed health and timestamp. A `202` acknowledges only admission. When the
capability is false, the separate test is unavailable and local SQL resources
retain their own capabilities.
See [provider admission and observation](api.md#provider-admission-and-observation).
The [native storage resource profile](configuration.md#storage-resource-profile)
selects the installed provider. Verify the service identity, approved artifact
and original lock custody before using it. The
[fixture qualification procedure](storage-provider.md#prepare-a-native-launch-package)
applies to separately enrolled disposable issuers.

Validation runs asynchronously outside HTTP workers. Checking, Ready and
Unavailable describe observations, with their times and errors; they do not
replace desired state. The provider proves the actual NFS binding, sentinel,
same-filesystem layout, hardlinks and atomic rename required by the selected
publication mode. An absent mount, wrong UUID, aliased/overlapping root or
unsupported semantics refuses use. There is no local-directory or automatic
copy-mode fallback. A copied sentinel on the wrong export is insufficient.

Existing nonempty archives require exact adoption with unchanged sentinel,
payloads, manifests and publication identities. Initialization is a separate,
explicit provider action for a genuinely new empty owned root. A missing
sentinel never authorizes initialization. Unknown content must remain untouched.
Record fixture ownership and capacity limits before test writes, and clean only
inventoried owned fixtures.
See the [provider initialization rules](storage-provider.md#initialize-only-a-new-owned-root).

An export can contain unrelated content. Protected policy may select a canonical
relative `archive_subdirectory` inside the approved export; HTTP registration
cannot choose that path. The provider resolves the exact client source as the
approved export plus that relative subpath and mounts it at
`managed_mount_base/<target_id>`. The archive remains the mount root, retaining
the existing mount and transactional initialization checks. Absent this optional
field, the approved export itself is mounted, preserving existing policy
behavior. The original adopted target always retains its exact bootstrap
root. It cannot gain a relative root or initialization permission from policy.

Initialization additionally requires protected `allow_initialization: true` and
an explicit confirmation bound to the target, exact spec/digest and archive UUID.
The default is false. Neither an empty-looking export nor a missing sentinel
supplies ownership or initialization authority. Validate/realize never initialize.
Changing either protected field requires a new policy version and corresponding
new admitted scope; accepted work retains its exact frozen policy.

An initialization request for an approved export without a named child refuses
with 422/HFAPI006. The receiver must currently approve the frozen target
policy version and digest. Missing approval refuses with 503/HFAPI023.
Existing or possible ownership, or pending provider work on that target,
makes a new initialization key conflict with 409/HFAPI007.
Read the original operation by its ID or retry its identical key. A previously
accepted, incompatible unclaimed initialization stays queued for review.
Operations behind it keep their order on that target. Other eligible targets
can proceed.

An administrator can read `GET /api/v3/storage-targets/{target_id}/spec-identity`
to obtain the current `target_id`, `archive_id`, `version`, `spec_version` and
`spec_digest` together. After independently verifying ownership of the new
location, submit `POST /api/v3/storage-targets/{target_id}/operations` with
an `Idempotency-Key`, `action: initialize`, `expected_version: version` and
`expected_spec_version: spec_version`. Set `initialize_confirmation` to the
four identity fields other than `version`, plus `confirm_empty_owned_root: true`.
Follow the returned `Location` for the operation. The native broker must
currently qualify the separate initialization actors and approved policy.
Missing capability refuses fresh admission with 503/HFAPI023. Retrying an
already accepted key preserves its exact request and original operation.

## Select a Library destination

Use `POST /api/v3/library/entries/save` with the complete `repository`,
`expected_version` (zero on create), the enabled `desired_target_id` and its
`expected_target_version`. Read the result at
`GET /api/v3/library/entry?type=model&id=org/model`. Save works while storage is
unavailable. Actual placement observations identify each copy's target, immutable
publication and observation time. Existing consumer locators remain valid under
their original publication and retention guarantees.

The Library has one repository identity across placements. For example, changing
`org/model` from A to B leaves A's copy intact. If B has no copy yet, it appears
as desired placement only. When `target_aware_execution_available` is true,
Sync separately admits work against the saved entry version and exact destination
specification, rechecks readiness before effects and can publish a copy on B.
Default changes affect new explicit selections only. They never retarget a saved
entry, accepted job, retry or legacy client. Target names are presentation, never
paths.

## Find existing copies

The target-qualified read profile is available under `/api/v3/reads`.
Filter Library or catalog results by `desired_target_id` to find configured
destinations, or by `target_id` to find observed copies. Each repository has
one Library identity. Its copies carry their own archive UUID, publication,
verification evidence and observation time. An unavailable source retains
its last selected inventory and its age. A target awaiting its first
inventory has unknown coverage.

For an exact reference, manifest or report, specify its target ID.
Each consumer locator identifies the archive's published export and the
exact immutable tree and manifest inside it. The original v1/v2 reads and
saved unqualified links stay pinned to the adopted archive. See the
[copy procedure](consumers.md#copy-an-exact-placement).

## Disable or retire a destination

If the target is the selected default, first select another enabled default.
Use `POST /api/v3/storage-targets/{target_id}/edit` with its current
`expected_version` and `name`, and set `desired_state` to `"draining"`.
Draining prevents new admissions and scheduling while accepted work keeps its
frozen destination. Once accepted jobs and provider operations are drained,
exact effects reconciled and executors proven stopped, read the target again
and submit a versioned edit to `"disabled"`. Retirement is an optional
subsequent versioned edit to `"retired"` and is irreversible. Disable and
retirement preserve the target identity, payloads, publications and consumer
locators. Unmount requires the provider capability and its separate drain
and stop proofs.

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

See [Storage provider security](storage-provider.md) for protected approval,
request scope, mount/identity proofs, initialization and blocked-work custody.

The provider rereads the qualified kernel views on each mount check. Repeated
small tables with identical bytes can share an immutable parse in the same
mode. [Parsing limits](adr/decision-172.md#parsing-repeated-kernel-observations)

Revalidate actual mount type/source/root, expected UUID and required link/rename
semantics at realization and before mutation. Protect mountpoint ancestors;
reject duplicate UUIDs, overlapping roots and physical aliases even when source
spellings differ. Capacity-domain identity resolves through protected policy, never a caller label
that invents independent capacity. Record it separately: two exports on one
NAS need not provide independent capacity. Do not sum them as independent free
space. No cross-target hardlinks, implicit movement, replication or increased
execution concurrency is introduced.

Writable semantic probes begin only after the expected sentinel passes. A mount
proof alone is insufficient. A selected subpath must be proven within the exact
approved parent export before any owned-root creation, with no nested mount or
symlink alias, then proven as the exact client source at the target mountpoint.
Initialization uses a separately confirmed empty-owned inspection;
it never treats a failed adoption check as permission to create identity.

Use the [guarded writer-side probe](storage-provider.md#observe-a-bare-export-from-the-writer)
to verify a provisioned server-read-only test share through a client mount with
`rw` enabled. A passing probe records the server's `EROFS` refusal and confirms no
entry appeared, without requiring an archive sentinel or producing a SQLite
outcome. A NAS installation receipt is needed only to identify an independently
prepared archive fixture imported for archive validation.

Target selection is not an ACL. REST/browser/MCP retain whole-Library metadata
trust; MCP retains exactly fourteen read-only tools. Each consumer must be entitled
to its target's entire server-enforced read-only published export, including any
restricted repositories. [Consumer copying](consumers.md) always pairs the selected
target/export with exact immutable publication evidence and relative locator base.
