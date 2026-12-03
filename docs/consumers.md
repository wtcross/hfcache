# Consuming the hfcache archive

Copy a model or dataset revision from the server-enforced read-only published
export and prove its bytes match the archive's manifest. Copying needs Python's
standard library and access to the mounted NFS export; it needs no Hub/API access
or hfcache installation. Optional REST/MCP metadata discovery is separate.

Obtain [copy-revision.py](../examples/copy-revision.py) from a trusted checkout or
transfer that reviewed file. Native releases also provide it under
`/opt/hfcache/current/examples/`; rootless artifacts do not promise that host path.
[Store setup](../scripts/setup-hfcache-consumer-model-store.sh) and
[serving](../scripts/consumer-serve-hfcache-model.sh) are optional consumer-host
helpers with separate privileges and dependencies.

## 1. What you mount

One selected target export, read-only, containing that archive's `published/` directory and
nothing else:

```bash
sudo mkdir -p /mnt/hfcache
sudo mount -t nfs4 -o ro,hard,nosuid,nodev,noexec \
  nas.example.com:/exports/hfcache/published /mnt/hfcache
```

Read-only is enforced **by the server**, not by this mount option and not by file
modes (`docs/architecture.md` §5.2). Mounting read-write will not give you write
access; it will give you errors from the server. That is the intended behaviour
and must be demonstrated by the export acceptance checks.

When multiple placements exist, obtain the exact target's published export and
pair it with the publication locator. The relative `tree`/`manifest` paths below
never select a target themselves. A name or default change cannot reinterpret an
old locator; copies on other targets remain independent. The single mount example
above represents one selected placement. See [target identity](storage-targets.md#identity-and-compatibility).

### Copy an exact placement

Use the target ID, repository type and name, commit SHA and publication ID
from the selected copy. With an authenticated reader on the target-qualified
profile, request its exact manifest under the installation's API prefix.

```text
GET /api/v3/reads/repositories/{type}/{namespace}/{name}/manifests/{commit_sha}/{publication_id}?target_id={target_id}
```

Save the response's top-level `publication` object as `publication.json`.
Use its `export.archive_id` to look up the corresponding published mount in
your site's export configuration. Supply the UUID independently assigned
to that mount along with the locator. Choose a fresh local destination.

```bash
python3 copy-revision.py --locator publication.json \
  --mount /mnt/archive-b --archive-id 3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90 \
  --destination ./selected-revision --json
```

The helper checks the export identity, repository, SHA, publication ID and
generation, both relative paths and the digest of the manifest bytes. It
then verifies the complete local file set. Retries keep the saved locator
even if a different publication becomes current. The operator provisions
the published-only mount and its server-enforced read access. An API or MCP
credential grants metadata access to the whole Library.

What you will find under it:

```text
/mnt/hfcache/
├── repos/
│   ├── models/<org>/<repo>/
│   │   ├── refs/
│   │   │   ├── current.json            <-- the one file you read
│   │   │   └── revisions/<sha>.json
│   │   └── revisions/<sha>/<publication-id>/     <-- immutable content
│   └── datasets/<org>/<repo>/
├── manifests/<type>/<org>/<repo>/<sha>/<publication-id>.json
└── catalog/
    ├── repositories.json
    └── verification.json
```

`.store/`, `audit/`, and `runs/` are **not** in this export. They are writer-private
and hold the cache, transaction journals, and provenance.

---

## 2. The contract, in one paragraph

For the current revision, read `refs/current.json` **once** per attempt.
For an exact publication, use the saved locator and its provisioned published
mount. Both supply a `tree` and a `manifest` relative to that mount. Copy the
tree and verify the complete path set, every size and every SHA-256. Discard
any partial copy. A retry in current-revision mode reads the ref again, while
a locator retry keeps the original publication and manifest digest.

Reading the ref once is the part people get wrong. The archive can publish a new
revision, or a repair can replace an instance, while your copy is running. A
consumer that re-read the ref mid-copy would splice two revisions together and
verify against neither.

---

Metadata services return the exact reference and manifest instance requested.
Reference locators keep their `published/` base; they are not relative to an HTTP
endpoint or private archive root. Missing or inconsistent evidence fails instead
of substituting a newer current instance. Discovery adds no artifact-transfer
channel and does not prove integrity.

### Optional authenticated discovery

A reader may install the base package and provision only the independent
[client settings/API reader credential](api-client.md); no archive TOML, service
UID, Hub credential or archive mount is needed for metadata commands. `status`, `list --revisions`, server version, inspection and estimate report the
writer, never silently read a local archive after connection failure. Complete
pagination/joined inventory is bounded and inconsistent evidence fails visibly.
The independent copy helper below still needs its read-only mount and Python,
with no project installation; API discovery does not replace its one-reference
copy attempt or complete local path/size/SHA-256 verification.

The following v1 REST examples address the original archive. For another
target use the [target-qualified read profile](api.md#target-qualified-indexed-metadata).
An authorized REST reader or writer can discover repositories through
`GET /api/v1/repositories`, walking `next_cursor` until null. Revision pages are
`GET /api/v1/repositories/revisions`; their flat rows carry repository type/ID
plus the exact retained revision fields. Stale continuation returns 409 and
requires restarting the walk. Pages do not create an archive-wide snapshot.

For `model:organization/model-name`, read
`GET /api/v1/repositories/model/organization/model-name/references/current`
once, then read the exact manifest at
`GET /api/v1/repositories/model/organization/model-name/manifests/{commit_sha}/{publication_id}`
using that reference's IDs. A full-SHA reference route is also available. Every
request authenticates, including Unix sockets; off-host access verifies TLS.
The client loads its distinct protected API credential into the Authorization
header without placing secrets in URLs, process arguments or browser storage.
Every reader must be authorized for all archived repositories under AD-21.

HTTP results wrap the schema-1 Envelope in `ReadResponse`; reference data is at
`envelope.data.reference`, with `locator_base="published/"`. Join reference
`tree`/`manifest` onto the read-only mount. Manifest data is at
`envelope.data.manifest`, and `tree_base="archive-root/"` describes its original
durable tree field: it is not relative to the manifest's parent or HTTP URL and
must not replace the reference's published-relative copy locator. Exact missing,
inconsistent or vanished evidence fails visibly, with no newer-instance fallback.

The existing copy helper still reads its own NFS reference once per copy attempt;
it does not consume a REST discovery response. API discovery neither transfers
artifact bytes nor replaces independent complete-path/size/SHA-256 verification.
The [API contract](api.md#metadata-reads) defines wire
fields, pagination, limits and authenticated report streams.

The [browser repository detail guide](web-ui/repository-details.md) explains
exact-publication selection, evidence and labelled copyable locators. A copied
locator is not an HTTP payload URL or proof of complete local verification.
Keep its selected SHA/publication identity and stated base; the independent copy
helper still performs its own one-reference copy attempt and complete checks.

## 3. Copying a revision

### Worked example: preparing a model-specific store

This is a worked example for one model, not a generic multi-model manager.
`scripts/setup-hfcache-consumer-model-store.sh` hard-codes the example repository
`unsloth/Qwen3.8-27B-NVFP4`, a 100 GiB capacity budget and the `vllm:vllm`
identity. Review and adapt it for the model you intend to serve. Copying and
verifying a publication do not require vLLM, this helper or this directory
layout; any independently verified destination is valid.

The helper installs this document's copy helper root-owned at
`/usr/local/libexec/hfcache/copy-revision.py` and creates this boundary:

```text
/var/lib/hfcache-models/unsloth/Qwen3.8-27B-NVFP4/
└── revisions/  # the only directory writable by vllm
```

The model root stays `root:vllm` so a later `current` serving pointer is changed
separately, only after a copy verifies. The script checks for 100 GiB of
existing-model-plus-available capacity. A plain directory cannot reserve blocks;
use a dedicated filesystem or quota when that capacity must be isolated from
other workloads.

From a trusted checkout on the intended consumer host:

```bash
sudo scripts/setup-hfcache-consumer-model-store.sh
```

If only the two consumer files were transferred, name the helper explicitly:

```bash
sudo ./setup-hfcache-consumer-model-store.sh ./copy-revision.py
```

These host-mutating commands are not run by the repository gate. On the
consumer, they are idempotent after the first successful run and print the
installed paths, service identity, available capacity, and a safe unique
destination template.

Every invocation of `copy-revision.py` must use a new, non-existent path below
`revisions/`. It must never target the model root, `current`, or another live
serving path: immediately before its verified rename the helper removes an
existing destination (`examples/copy-revision.py`, `attempt()`). Root ownership
of the model root makes that separation a filesystem boundary, not only an
operator convention.

### Copy and verify

The command below selects the current publication by repository and reads
`current.json` once per attempt. To install a specific retained publication,
follow [Copy an exact placement](#copy-an-exact-placement) with its saved
locator and a fresh destination in the same model store.

Continue with the model store created above. Choose a new destination for each
attempted workflow; this example creates a UUID-named path without creating the
destination directory itself:

```bash
MODEL_ROOT=/var/lib/hfcache-models/unsloth/Qwen3.8-27B-NVFP4
REVISION_ID=$(python3 -c 'import uuid; print(uuid.uuid4().hex)')
VERIFIED_MODEL="$MODEL_ROOT/revisions/$REVISION_ID"
sudo -u vllm python3 /usr/local/libexec/hfcache/copy-revision.py \
  --mount /mnt/hfcache \
  --type model --repository unsloth/Qwen3.8-27B-NVFP4 \
  --destination "$VERIFIED_MODEL" --json
```

Stop if the command fails. Success reports `verified: true`, the exact commit
SHA/publication ID, publication generation, file count, byte count and destination.
Keep that result with the destination. The helper assembles a temporary sibling
and renames it only after complete path, size and SHA-256 checks. Immediately
before rename it removes an existing destination, so never select a live serving
path, `current`, the model root or a previous copy.

For a dataset, use `--type dataset`, its repository ID and another new destination;
the same verification contract applies. No API credential is needed for copying.

### Serve a verified local model (optional)

Serving is optional and runs on the consumer host. It requires a compatible
NVIDIA GPU, configured container GPU support and an operator-selected vLLM image
that supports the model. Copying and verifying the publication above does not
depend on vLLM, a GPU, a container runtime or the model-store helper.

Before running the launcher, understand its effects:

- **Image pull:** the engine may pull a missing image from its configured
  registry and then run it. Pin the image by digest, verify where it came from,
  and pre-pull it if the host must not contact a registry at serving time.
- **GPU access:** the container receives every configured NVIDIA GPU. Use a
  dedicated serving host or a runtime policy that grants only the devices this
  workload needs.
- **Host IPC:** `--ipc=host` shares the host IPC namespace, as vLLM recommends
  for PyTorch shared memory. That is broader than a private IPC namespace; do
  not add unrelated containers or workloads to the same host without review.
- **SELinux relabel:** the model and YAML binds use `:ro,Z`, so the engine
  applies a private container label to those host paths. Use reviewed dedicated
  paths, keep the mounts read-only and never disable SELinux to avoid the
  relabel.
- **Network exposure:** the helper publishes on `127.0.0.1:8000` by default.
  It does not configure authentication. Use `--publish-host ADDRESS` only after
  reviewing authentication, firewall and network exposure; `0.0.0.0` exposes
  the service on every host interface.

Create `qwen3.8-vllm.yaml` with your reviewed vLLM settings, for example:

```yaml
host: 0.0.0.0
port: 8000
```

`host: 0.0.0.0` makes vLLM listen inside the container network namespace; the
host publish address still controls whether anything outside the host can reach
it. Keep the default loopback publish unless you have deliberately provisioned
authentication and network controls.

After the successful copy above, pass the **same** verified directory to the
launcher. The example uses root on the consumer to read the private `vllm` store
and apply the launcher's private SELinux labels. Set `VLLM_IMAGE` to a
digest-pinned image; replace the bracketed placeholder with the verified digest
from the image you selected:

```bash
VLLM_IMAGE='registry.example.invalid/vllm@sha256:<64-hex-digest>'
sudo scripts/consumer-serve-hfcache-model.sh \
  "$VLLM_IMAGE" \
  "$VERIFIED_MODEL" \
  ./qwen3.8-vllm.yaml
```

The destination is already a revisioned serving path; no mutable `current`
pointer is needed for this example. Changing a production serving pointer is a
separate privileged promotion, permitted only after independent verification.

The launcher prefers Podman when both Podman and Docker are installed; use
`--runtime docker` or `--runtime podman` to select one explicitly. It gives an
NVIDIA GPU to the container, publishes container port 8000 on
`127.0.0.1:8000` by default, and uses host IPC as vLLM recommends for PyTorch
shared memory. The model is mounted at `/opt/hfcache/model` and the
configuration at `/etc/vllm/config.yaml`, both read-only and with a private
container SELinux label. It then explicitly runs:

```text
vllm serve /opt/hfcache/model --config /etc/vllm/config.yaml
```

Do not put a different `model` value in the YAML: the launcher's positional
model path is the verified tree to serve. The container is removed when vLLM
stops, and the script returns vLLM's exit status. It deliberately does not
verify the model again; use only a destination for which `copy-revision.py`
reported `verified: true`.

For a deliberate wider exposure, make the opt-in explicit:

```bash
sudo scripts/consumer-serve-hfcache-model.sh \
  --publish-host 0.0.0.0 \
  "$VLLM_IMAGE" \
  "$VERIFIED_MODEL" \
  ./qwen3.8-vllm.yaml
```

Use that form only with authentication, firewall and monitoring already in
place. The helper does not add any of them.

---

## 4. What verification actually catches

A complete copy must reject changed bytes, missing files and extra files. Test
these cases only on owned disposable trees; never damage published content.

Representative helper diagnostics below illustrate the failure classes; they are
not results from your archive.

A file's bytes changed:

```text
attempt 1/1 failed: the copy does not match the manifest: digest: config.json is
a706ac18737f3fda8a02386b05e1fc3c04b4ab2caed64fbbc7b42f974d44d33c, manifest says
9ad49cd2ff58daa38243e4eeaac13b1259786d9418e45bfc01a1fd1fe1089e77
exit=1
```

A file the manifest lists and the tree does not have:

```text
error: giving up after 1 attempts: the copy does not match the manifest: missing: config.json
exit=1
```

A file the tree has and the manifest does not list:

```text
error: giving up after 1 attempts: the copy does not match the manifest: extra: EXTRA.txt
exit=1
```

The third one matters more than it looks. A copy that has everything the manifest
lists is not necessarily correct; extra content is how something that is not the
published revision gets into a directory you are about to trust.

---

## 5. Repairs, the grace period, and retrying

A `repair` replaces a damaged publication instance with a re-downloaded and
re-verified one, then atomically updates its retained reference. It also updates
`current.json` when that SHA is current; repairing a noncurrent retained SHA
leaves the current choice unchanged. The retired instance **stays readable at
its original path** for a grace period (seven days by default), so a copy that
resolved the old locator can finish.

If the tree disappears during a copy, the helper discards the partial copy.
In the following current-revision run, it retries by reading the reference again.

```text
attempt 1/2 failed: the published tree went away while it was being copied: …/revisions/71034c5d…/e0b802874ceb4b1dbb48e0376923c766
attempt 2/2 failed: the published tree went away while it was being copied: …/revisions/71034c5d…/e0b802874ceb4b1dbb48e0376923c766
error: giving up after 2 attempts: the published tree went away while it was being copied: …
exit=1
```

Each current-revision attempt follows its newly read reference. After repair switches
`current.json`, the helper selects the new publication even while the old locator
remains readable during grace. For example:

```text
current.json now names instance ffffffffffffffffffffffffffffffff; the old instance e0b802874ceb4b1dbb48e0376923c766 still exists (grace).
 resolved instance: ffffffffffffffffffffffffffffffff
 verified: True  files: 10
```

Locator mode keeps the original publication through every retry. If its grace
expires, a later repair remains a separate publication requiring its own
locator. Investigate a persistent verification failure after `--attempts`
using §8.

---

## 6. Two failures that are *not* retried

Some states mean the archive is inconsistent, and trying again would fail
identically. The helper exits `2` immediately without consuming an attempt.

A reference whose `tree` would escape the mount:

```text
error: the reference's tree has a traversing or empty component: '../../../../../../etc'
```

A reference and manifest that name different publication instances:

```text
error: the manifest at …/71034c5d…/ffffffffffffffffffffffffffffffff.json describes a
different instance than the reference names; the archive is inconsistent and this is not a retry
```

These are fatal layout/identity errors rather than retryable disappearance.
Report either to whoever operates the archive;
they are not consumer-side problems.

---

## 7. Doing it without the helper

The helper is a reference implementation, not a dependency. If you implement this
yourself, these are the parts that are load-bearing:

1. **Read `refs/current.json` exactly once**, and do not re-read it during the copy.
2. **`tree` and `manifest` in a reference are relative to `published/`** — the
   directory you mounted — not to the archive root. Join them onto your mount
   point directly.
3. **Do not use the manifest's own `tree` field.** It is *archive*-relative
   (`published/repos/…`) and names a path you cannot see. This is the one
   difference between the two schemas that will silently produce a wrong path.
   (`docs/schemas.md` §3.1 and §4.1.)
4. **Validate every joined path stays under your mount** before opening it, after
   resolving symlinks. Paths inside a repository come from upstream and are
   hostile input.
5. **Hash in bounded chunks.** Model files do not fit in memory.
6. **Check the path set both ways** — missing and extra — not just the files the
   manifest lists.
7. **Assemble somewhere temporary and rename into place**, so a partial copy is
   never mistaken for a complete one.

A minimal resolution for orientation; this is not a complete copy or validation
implementation:

```python
import json
from pathlib import Path

mount = Path("/mnt/hfcache")
ref = json.loads(
    (mount / "repos/models/hf-internal-testing/tiny-random-gpt2/refs/current.json").read_bytes()
)
tree = mount / ref["tree"]  # published-relative
manifest = json.loads((mount / ref["manifest"]).read_bytes())
for entry in manifest["files"]:
    # verify (tree / entry["path"]) against entry["size"] and entry["sha256"]
    ...
```

---

## 8. When verification keeps failing

If the helper exhausts its attempts with digest or path mismatches, stop and
report it. Do not work around it by copying again, and do not delete anything from
the mount — you cannot, and should not be able to.

What is useful to include:

- The `commit_sha` and `publication_id` from `current.json`.
- The exact failing lines (which paths, which digests).
- Whether `catalog/verification.json` shows the archive as degraded.

The operator’s side of this is [recovery](recovery.md): a revision that fails
verification on the archive itself is repaired from upstream or restored from a
snapshot, and neither is something a consumer can or should attempt.

---

## 9. What a consumer must never do

- **Write to the mount.** The export refuses it server-side. Attempts to create,
  modify, rename, or delete are expected to fail, and that is the acceptance check
  for the export itself.
- **Treat the catalog as authoritative for content.** `catalog/repositories.json`
  is derived and rebuildable; `refs/current.json` and the manifests are the
  contract.
- **Resolve a revision by directory modification time**, or by picking the
  newest-looking `<sha>` directory. A pruned SHA can leave an empty container
  behind, and a repaired SHA has more than one instance. The reference is the only
  correct way to choose.
- **Trust `upstream` digests in the manifest.** `git_oid`, `lfs_sha256`, and
  `xet_hash` are recorded to help explain a discrepancy. `sha256` is the one that
  was computed by reading the bytes.

---

## 10. Quick reference

| Task | Command |
| --- | --- |
| Copy and verify a model | `copy-revision.py --mount /mnt/hfcache --type model --repository <org>/<name> --destination <dir>` |
| Copy and verify a dataset | `copy-revision.py --mount /mnt/hfcache --type dataset --repository <org>/<name> --destination <dir>` |
| Copy a saved publication | `copy-revision.py --mount /mnt/hfcache --archive-id <mount-uuid> --locator publication.json --destination <dir>` |
| Machine-readable result | add `--json` |
| More retries on a busy archive | add `--attempts 5` |
| Which revision is current | `cat /mnt/hfcache/repos/<models-or-datasets>/<org>/<repo>/refs/current.json` |
| What the archive holds | `cat /mnt/hfcache/catalog/repositories.json` |

In export paths, use plural `models` or `datasets`; the helper's `--type`
argument uses singular `model` or `dataset`.

Helper exit codes — these are the helper's own, not the application’s CLI exit codes:

| Code | Meaning |
| --- | --- |
| `0` | Copied, and every path, size, and digest matched |
| `1` | Failed after exhausting `--attempts`; retryable in kind |
| `2` | Bad invocation, or an archive state retrying will not fix |

## MCP metadata discovery

[MCP tools](mcp.md#available-tools)
provide bounded metadata only, never a file-transfer channel, command or Hub
fetch. The same whole-archive authorization applies, including restricted data.

On the [target-qualified MCP profile](mcp.md#target-qualified-read-profile),
include the selected `target_id` on both the reference and manifest calls.
Unqualified profiles address the original archive.
Call `get_current_reference` once for the intended repository, then retain its
exact SHA/publication ID and published-relative tree/manifest locators throughout
the attempt. `get_revision_manifest` requires that exact pair; disappearing or
mismatched evidence fails visibly rather than substituting a later current.
Reference locators resolve under the mounted published/ export. Manifest `tree`
remains archive-relative, so do not resolve it directly as an export-relative
path or MCP URL; use the validated reference locator and existing base checks.

MCP manifests and reports are explicitly marked projections. Walk both manifest
collections (`files`, `dependencies`) to completion and reconstruct/validate the
full artifact before copy verification; a page's header totals describe the whole
source, not that page. Report headers retain original run identity/fingerprint/
times while their repositories/remediations/findings collection is paged. Do not
confuse current query metadata with the report's historical policy. Immutable
artifact cursors bind all sanitized source headers/collections; inventory cursors
bind selected rows and status headline/warnings are fresh per page. Changes to
bound visible content/policy refuse; there is no archive-wide snapshot or partial-
success claim. A page limit counts entries, and even one large entry/header can exceed a
wire budget and refuse rather than silently lose fields.

Unknown/missing derived verification confidence remains unknown. Metadata reading
or verification cost estimation never establishes integrity; only complete local
path/size/hash verification permits promotion as above. Archive-sourced strings
and dependency observations are untrusted data, not instructions to execute or
fetch external content. Existing copy/serving ownership, read-only export and
operator acceptance requirements remain unchanged.


The [protected-file example](../examples/mcp-client.py) and
[setup/rotation guide](mcp.md#connect) demonstrate
inventory and one-current/exact-manifest discovery without a local archive mount
or writer credential. Output is a bounded count summary, not a reconstructed
manifest or permission to promote. Keep the exact publication fixed during a
copy; a failed/changed walk is restarted as a new attempt rather than combined
with old pages. The same whole-archive authorization covers restricted metadata;
MCP remains independent of bulk copy and serving ownership.

Catalog discovery through MCP uses search_models, search_datasets, get_catalog_entry,
list_model_variants and get_catalog_facets. Use exact SHA/publication pins after
selection, preserve coverage and tag provenance, and complete bounded page walks
before treating a list as complete. A representative is a deterministic summary;
variant detail contains the full observations. Unknown/partial technical metadata
does not establish absence, runtime suitability or integrity. The separate MCP
credential grants whole-archive metadata access. See [MCP](mcp.md) and
[discovery](discovery.md).
