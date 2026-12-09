# hfcache Durable Schemas

| Field | Value |
| --- | --- |
| Status | Normative contract for implementation |
| Schema version | All formats begin at `1` |

Durable archive and operation evidence is versioned JSON. Policy and rendered
TOML are distinct configuration domains. Archive formats live
on the archive filesystem; independent operation control state (§13) and scheduled observation handles (§14) live in private local storage.
Local SQLite holds indexed observations and the separately selected product/job
authority; neither the database nor its sidecars may live on NFS (`AD-12`).
This document defines each format
precisely enough that a reader with no access to the source can validate an
archive, and that a future version can be recognised and refused rather than
misread.

## 1. Conventions

These are the archive-model serialization conventions; independent control,
handle and deployment families explicitly identify their own validators and any
family-specific representation below.

| Rule | Requirement |
| --- | --- |
| Encoding | UTF-8, no BOM |
| Serialization | JSON with **sorted keys**, **2-space indentation**, `(",", ": ")` separators, `ensure_ascii=false`, and a single trailing newline. Durable files are indented because operators read and diff them during an incident; the `--json` envelope goes through the same serializer with indentation off, because it is one machine-read line on a pipe (`docs/cli.md` §4) |
| Determinism | Identical logical content produces byte-identical files. Arrays are sorted by a documented key, never by iteration order |
| Timestamps | RFC 3339 UTC with microsecond precision and a literal `Z`: `2026-07-24T20:57:31.123456Z`. Local time is never written |
| Durability | Written to a temporary sibling in the same directory, `fsync`ed, then `rename(2)`d into place; the parent directory is `fsync`ed afterwards |
| Paths | Archive path fields are relative POSIX, without a leading `/`, without `.` or `..` segments, and validated to stay under their root (`FS-09`). Archive paths use the **archive root**, except `tree`/`manifest` in a reference (§4), which are relative to **`published/`** for consumer mounts. API control-state names (§13) use a separate local directory. §14's endpoint is an explicit management authority (`unix:` plus absolute socket path or normalized API URL), not an archive locator |
| Digests | Lowercase hex |
| Commit SHAs | Full 40-character lowercase hex; abbreviations are never written |
| Absent values | `null` for a known-but-unset value; a key is never omitted from a written object |
| Byte counts | Logical bytes as reported by `st_size`, not on-disk allocation. Compression and deduplication make physical size a storage-layer property, reported separately and never mixed into these fields |

### 1.1 Version compatibility

Every file requires explicit version metadata. JSON key order does not make
`schema_version` the first serialized key: keys remain sorted. A mandatory
version field is distinct from optional model defaults.

- A file whose `schema_version` is **less** than the running version is read
  through an explicit migration path, or the command stops and names the file.
- A file whose `schema_version` is **greater** than the running version is never
  read speculatively. The command stops, reports the file and both versions, and
  changes nothing (`AD-16`). This is what makes a rollback to a previous release
  safe: an older binary refuses newer state instead of misinterpreting it.
- Known-version models reject unknown keys and report their locations; they
  never silently drop them. The journal reader is the explicit exception:
  it retains unknown top-level fields separately and preserves them on a
  rewrite. Preservation does not authorize recovery or deletion when that
  command requires supported, unambiguous evidence.

The journal-only preservation rule is enforced by `transactions.read_journal`
and `JournalFile.dump` (decision 20); it does not widen strict model authority.

MCP `MetadataRead` and paged manifest/report projections are transport
objects, not durable formats or a schema widening. Artifact projections are
explicitly marked `projection=true` and omit collections from original headers. Header totals
and report provenance still describe complete validated source evidence. Reassemble
all required pages/collections and validate before treating them as the original
manifest/report; never feed a partial header/page to a durable model or consumer
verification as complete. Exact identity/locator bases remain unchanged. See
[MCP output/pages](mcp.md#metadata-output-and-pages), [decision 125](adr/decision-125.md).

Durable schema migrations must be backward-aware. They must never rewrite all
manifests without both a backup and an explicit migration command. Ordinary
startup, reads and recovery do not authorize such a migration.

## 2. Archive sentinel — `.hfcache-root`

Written exactly once by `archive init`, last in the sequence, after the directory
structure is durable (`FS-23`). Never rewritten.

```json
{
  "archive_id": "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90",
  "created_at": "2026-07-24T20:57:31.123456Z",
  "created_by": {
    "application_version": "1.0.0",
    "hostname": "hfcachewriter.lab.example.com"
  },
  "layout_version": 1,
  "schema_version": 1
}
```

| Field | Type | Meaning |
| --- | --- | --- |
| `archive_id` | UUID string | Must equal `storage.archive_id`; the interlock against writing to the wrong mount (`FS-01`, `FS-03`) |
| `created_at` | timestamp | When initialization completed |
| `created_by` | object | Provenance of the initialization |
| `layout_version` | int | Version of the directory layout in `docs/architecture.md` §5.1 |
| `schema_version` | int | `1` |

## 3. Revision manifest

Path: `published/manifests/<type>/<org>/<repo>/<sha>/<publication-id>.json`

The manifest is the archive's evidence. It is immutable once published (`FS-06`):
its expected sizes and digests are never rewritten to match a later observation,
including by `repair` (`AD-13`, `AD-18`).

```json
{
  "application_version": "1.0.0",
  "commit_sha": "0123456789abcdef0123456789abcdef01234567",
  "dependencies": [
    {
      "confidence": "high",
      "declared": false,
      "detected_id": "meta-llama/Llama-3.1-8B",
      "managed": false,
      "source_field": "base_model",
      "source_file": "README.md"
    }
  ],
  "download_completed_at": "2026-07-24T20:41:02.556000Z",
  "download_started_at": "2026-07-24T20:38:17.004000Z",
  "file_count": 14,
  "files": [
    {
      "path": "config.json",
      "provenance": {
        "cache_root": "canonical",
        "hash_reused_from": null,
        "hashed": true,
        "source": "hub_download"
      },
      "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
      "size": 812,
      "upstream": {
        "git_oid": "b6fc4c620b67d95f953a5c1c1230aaab5db5a1b0",
        "lfs_sha256": null,
        "xet_hash": null
      }
    }
  ],
  "first_observed_at": "2026-07-24T20:38:11.882000Z",
  "hub_endpoint": "https://huggingface.co",
  "huggingface_hub_version": "0.36.0",
  "publication_generation": 1,
  "publication_id": "9f14c0b7a2d4423fa0e6b1c8d95e3f27",
  "publication_mode": "hardlink",
  "published_at": "2026-07-24T20:41:44.310000Z",
  "python_version": "3.14.6",
  "repair": null,
  "repository_id": "organization/model-name",
  "repository_type": "model",
  "requested_revision": "main",
  "schema_version": 1,
  "total_bytes": 486123904,
  "tree": "published/repos/models/organization/model-name/revisions/0123456789abcdef0123456789abcdef01234567/9f14c0b7a2d4423fa0e6b1c8d95e3f27",
  "verification": {
    "algorithm": "sha256",
    "completeness_checked": true,
    "hashed_bytes": 486123904,
    "hashed_objects": 14,
    "outcome": "verified",
    "reused_digests": 0,
    "verified_at": "2026-07-24T20:41:39.771000Z"
  },
  "verified_at": "2026-07-24T20:41:39.771000Z"
}
```

### 3.1 Top-level fields

| Field | Type | Notes |
| --- | --- | --- |
| `schema_version` | int | `1` |
| `repository_id`, `repository_type` | str | `<org>/<repo>` and `model` \| `dataset` |
| `requested_revision` | str | The configured reference, as written by the operator |
| `commit_sha` | str | The resolved immutable SHA that was actually downloaded |
| `publication_id` | str | 32 hex; identifies this materialization |
| `publication_generation` | int | Immutable per-repository ordering key (`AD-05`, `FS-20`) |
| `tree` | str | Archive-relative path of the immutable publication directory |
| `hub_endpoint` | str | Endpoint the content came from |
| `first_observed_at` | timestamp | When this SHA was first resolved for this repository |
| `download_started_at`, `download_completed_at` | timestamp | Bounds of the snapshot download |
| `verified_at` | timestamp | When ingestion hashing completed |
| `published_at` | timestamp | When the instance directory was renamed into place |
| `application_version`, `python_version`, `huggingface_hub_version` | str | The stack that produced this manifest |
| `file_count`, `total_bytes` | int | Must equal `len(files)` and `sum(f.size)` |
| `files` | array | Sorted byte-wise ascending by `path`; see §3.2 |
| `dependencies` | array | Sorted by `(source_file, source_field, detected_id)`; see §3.3 |
| `verification` | object | See §3.4 |
| `publication_mode` | str | `hardlink` \| `copy` |
| `repair` | object \| null | Non-null only when this instance replaces a damaged one; see §3.5 |

### 3.2 `files[]`

| Field | Type | Notes |
| --- | --- | --- |
| `path` | str | Repository-relative POSIX path, spelling and case preserved exactly |
| `size` | int | Logical size in bytes |
| `sha256` | str | Locally computed digest of the bytes as published |
| `upstream` | object | `git_oid`, `lfs_sha256`, `xet_hash`, each `null` when the Hub does not supply it |
| `provenance` | object | How these bytes were obtained; see below |

`upstream` values are **comparison values only**. They are recorded because they
help explain a discrepancy later, never because they substitute for reading the
bytes (`AD-18`).

`provenance`:

| Field | Type | Notes |
| --- | --- | --- |
| `source` | str | `hub_download` \| `cache_reuse` \| `repair_download` |
| `cache_root` | str | `canonical` (`.store/hub`) \| `repair` (`.store/repair/<txn>/hub`) |
| `hashed` | bool | Whether this object was read and hashed during this operation |
| `hash_reused_from` | object \| null | When `hashed` is false: `{ "commit_sha": ..., "publication_id": ... }` naming the verified retained publication whose inode was proven identical |

`hashed = false` is permitted **only** with a non-null `hash_reused_from`
identifying a retained, already-verified publication proven to be the same
physical inode with the same size. Every other case must hash.

### 3.3 `dependencies[]`

| Field | Type | Notes |
| --- | --- | --- |
| `detected_id` | str | Repository or model identifier as written upstream, verbatim |
| `source_file` | str | Repository-relative file the observation came from |
| `source_field` | str | Metadata field, e.g. `base_model`, `base_model_name_or_path` |
| `confidence` | str | `high` \| `medium` \| `low` |
| `declared` | bool | Whether `detected_id` appears in `declared_dependencies` |
| `managed` | bool | Whether `detected_id` is itself a configured repository |

Detection reads static metadata only and never executes repository content
(`AD-07`, `AD-15`). Unparseable or ambiguous metadata is recorded with `low`
confidence rather than guessed at or skipped silently.

### 3.4 `verification`

| Field | Type | Notes |
| --- | --- | --- |
| `algorithm` | str | `sha256` |
| `outcome` | str | `verified` — a manifest is only published after ingestion verification succeeds |
| `verified_at` | timestamp | Completion of ingestion hashing |
| `hashed_objects`, `hashed_bytes` | int | What this operation actually read |
| `reused_digests` | int | Count of `files[]` entries with `hashed = false` |
| `completeness_checked` | bool | Whether the local-only completeness check passed |

### 3.5 `repair`

`null` for an ordinary publication. For a repair instance:

| Field | Type | Notes |
| --- | --- | --- |
| `repair_of` | str | Publication ID of the instance being replaced |
| `repair_of_manifest` | str | Archive-relative path of the original manifest, preserved byte-for-byte |
| `transaction_id` | str | The repair transaction |
| `reason` | str | Stable code plus operator-supplied context |
| `repaired_at` | timestamp | When the replacement instance was published |

A repair manifest copies the original's `files[]` expected `path`, `size`, and
`sha256` set exactly, and preserves `publication_generation`. Only
`publication_id`, `tree`, `provenance`, timestamps, and this block differ.

## 4. References

### 4.1 `refs/current.json`

Path: `published/repos/<type>/<org>/<repo>/refs/current.json`

The one file a consumer must read. Replaced by atomic rename, never edited
(`FS-08`), and written only when the target actually changes.

```json
{
  "commit_sha": "0123456789abcdef0123456789abcdef01234567",
  "manifest": "manifests/models/organization/model-name/0123456789abcdef0123456789abcdef01234567/9f14c0b7a2d4423fa0e6b1c8d95e3f27.json",
  "publication_generation": 1,
  "publication_id": "9f14c0b7a2d4423fa0e6b1c8d95e3f27",
  "repository_id": "organization/model-name",
  "repository_type": "model",
  "schema_version": 1,
  "tree": "repos/models/organization/model-name/revisions/0123456789abcdef0123456789abcdef01234567/9f14c0b7a2d4423fa0e6b1c8d95e3f27",
  "updated_at": "2026-07-24T20:41:44.902000Z"
}
```

`tree` and `manifest` are relative to the **`published/` directory**, which is the
consumer's mount point — not to the archive root. A consumer therefore joins them
directly onto its mount path, and validates that the result stays under it.

### 4.2 `refs/revisions/<sha>.json`

Path: `published/repos/<type>/<org>/<repo>/refs/revisions/<sha>.json`

Identical field set to `current.json`. One exists for exactly the set of retained
SHAs (`FS-11`); it names which publication instance of that SHA is active, which
is what makes a repair a single atomic reference switch rather than a rewrite.

`current.json` always names a SHA that also has a `refs/revisions/<sha>.json`, and
both must agree on `publication_id`.

## 5. Catalog

Derived state (`FS-16`, `AD-12`). Both files are rebuilt from immutable manifests
and references, and are never treated as authoritative.

### 5.1 `catalog/repositories.json`

```json
{
  "archive_id": "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90",
  "generated_at": "2026-07-24T20:41:45.010000Z",
  "repositories": [
    {
      "current": {
        "commit_sha": "0123456789abcdef0123456789abcdef01234567",
        "publication_generation": 1,
        "publication_id": "9f14c0b7a2d4423fa0e6b1c8d95e3f27"
      },
      "enabled": true,
      "first_published_at": "2026-07-24T20:41:44.310000Z",
      "last_published_at": "2026-07-24T20:41:44.310000Z",
      "last_run_status": "published",
      "last_seen_at": "2026-07-24T20:41:44.310000Z",
      "managed": true,
      "repository_id": "organization/model-name",
      "repository_type": "model",
      "requested_revision": "main",
      "revisions": [
        {
          "commit_sha": "0123456789abcdef0123456789abcdef01234567",
          "file_count": 14,
          "publication_generation": 1,
          "publication_id": "9f14c0b7a2d4423fa0e6b1c8d95e3f27",
          "published_at": "2026-07-24T20:41:44.310000Z",
          "total_bytes": 486123904,
          "verification_state": "verified"
        }
      ],
      "upstream_state": "ok",
      "warnings": ["HFDEP001"]
    }
  ],
  "schema_version": 1
}
```

| Field | Notes |
| --- | --- |
| `repositories` | Sorted by `(repository_type, repository_id)` |
| `managed` | Whether the repository is present in the current configuration. A repository removed from configuration keeps its data and appears with `managed: false` (`AD-06`) |
| `enabled` | The configured `enabled` flag; `null` when `managed` is false |
| `current` | `null` if nothing has been published yet |
| `revisions` | Sorted ascending by `publication_generation` — the retention order (`AD-05`) |
| `verification_state` | `verified` \| `unverified` \| `failed` |
| `upstream_state` | `ok` \| `not_found` \| `forbidden` \| `unreachable` \| `unknown`. Never a reason to delete anything (`AD-06`) |
| `last_run_status` | The per-repository status from the most recent run touching it |
| `warnings` | Stable warning codes currently outstanding |

### 5.2 `catalog/verification.json`

```json
{
  "archive_id": "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90",
  "generated_at": "2026-07-24T21:10:03.400000Z",
  "last_full_verification": {
    "completed_at": "2026-07-24T21:09:58.220000Z",
    "duration_seconds": 612.4,
    "outcome": "clean",
    "report": "runs/20260724T205931Z-4c1e8a55b0d24f1e9a3c7d2b6f80e114.json",
    "started_at": "2026-07-24T20:59:45.800000Z",
    "throughput_bytes_per_second": 794000000.0,
    "unique_bytes": 486123904,
    "unique_objects": 14
  },
  "outstanding_failures": [],
  "repositories": [
    {
      "repository_id": "organization/model-name",
      "repository_type": "model",
      "revisions": [
        {
          "commit_sha": "0123456789abcdef0123456789abcdef01234567",
          "outcome": "clean",
          "publication_id": "9f14c0b7a2d4423fa0e6b1c8d95e3f27",
          "verified_at": "2026-07-24T21:09:58.220000Z"
        }
      ]
    }
  ],
  "schema_version": 1
}
```

`last_full_verification.report` is archive-relative like every field outside a
reference, so it names a path under `runs/` that a consumer cannot resolve from
its own mount. That is intended: it is provenance for the operator, not something
a consumer is expected to follow.

`outstanding_failures` is the archive's health headline: a non-empty array means
`hfcache status` reports the archive as degraded until an operator resolves it.
Entries are never cleared by a later run that simply does not re-check the same
object; they are cleared only by a verification that re-reads it successfully,
by a completed repair, or by the revision ceasing to be retained — a pruned
revision does not exist, and an archive reported permanently degraded over
content it no longer holds carries a signal nobody can clear.

`publication_id` is nullable in both `outstanding_failures[]` and
`repositories[].revisions[]`, for the single case §7 gives: a reference that
would not parse names no publication instance. `commit_sha` is additionally
nullable in `outstanding_failures[]` — and only there, never in
`repositories[].revisions[]` — for §7's single case of a `current.json` that
would not parse, which names no revision either. The clearing rule for such an
entry follows from what re-reads the reference: only `--full` does, so a
narrower run carries the entry forward untouched, a `--full` clears it — or
re-adds it with `first_seen_at` preserved while the reference is still
unreadable — and it leaves with its repository if the repository leaves
`published/`.

`repositories[].revisions[]` is sorted ascending by `commit_sha` and holds at
most one entry per revision — it records the *most recent* outcome, not a
history. The run reports under `runs/` are the history.

Verification writes its durable report before publishing the catalog that names
it. Every non-estimate verification holds the common archive lock from target
resolution through hashing, report write and the entire catalog read/merge/write
(decision 110). Atomic replacement alone cannot preserve unrelated updates when
two writers merge the same old catalog. Persistence helpers require existing
caller ownership and never take a nested lock. This changes no schema-1 field,
format, confidence key or finding-clearing rule.

Both catalogs are derived (`FS-16`). A `verification.json` that is absent or
unreadable means every revision reads `unverified`: derived state may lower the
confidence this application reports and may never raise it.

A revision entry is keyed by `(repository_type, repository_id, commit_sha,
publication_id)`, and the publication id is part of the key rather than
decoration (decision 62). A verification re-reads the bytes of one published
*instance*, and two instances of one SHA are different bytes in different places
— a repair replaces one, and a prune followed by a later republication of the
same SHA produces another. An entry whose `publication_id` is null therefore
raises nobody's confidence: it cannot be attributed to anything on disk, so every
instance reads `unverified` against it.

## 6. Run report

Path: `runs/<YYYYMMDD>T<HHMMSS>Z-<run-id>.json`, one per invocation of a mutating
or reporting command.

```json
{
  "application_version": "1.0.0",
  "archive_id": "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90",
  "command": "sync",
  "completed_at": "2026-07-24T20:41:46.002000Z",
  "config_fingerprint": "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90",
  "errors": [],
  "exit_code": 0,
  "hostname": "hfcachewriter.lab.example.com",
  "huggingface_hub_version": "0.36.0",
  "invocation_mode": "systemd",
  "outcome": "success",
  "python_version": "3.14.6",
  "repositories": [
    {
      "downloaded_bytes": 486123904,
      "duration_seconds": 207.3,
      "errors": [],
      "file_count": 14,
      "hashed_bytes": 486123904,
      "publication_generation": 1,
      "publication_id": "9f14c0b7a2d4423fa0e6b1c8d95e3f27",
      "pruned": null,
      "repository_id": "organization/model-name",
      "repository_type": "model",
      "requested_revision": "main",
      "resolved_commit_sha": "0123456789abcdef0123456789abcdef01234567",
      "reused_bytes": 0,
      "status": "published",
      "warnings": []
    }
  ],
  "run_id": "4c1e8a55b0d24f1e9a3c7d2b6f80e114",
  "schema_version": 1,
  "started_at": "2026-07-24T20:38:11.500000Z",
  "totals": {
    "downloaded_bytes": 486123904,
    "hashed_bytes": 486123904,
    "published_bytes": 486123904,
    "pruned_logical_bytes": 0,
    "reused_bytes": 0,
    "xet_cache_peak_bytes": 12884901888
  },
  "warnings": []
}
```

`invocation_mode` is `systemd` or `interactive`, describing whether the executing
host process has systemd's `INVOCATION_ID`. It is not proof that a timer, rather
than a manual client, submitted work. A systemd-hosted daemon retains `systemd`
for its domain reports; authenticated submitter and request/operation relationships
belong to separate API receipt metadata, not a new run-report enum or field
([decision 111](adr/decision-111.md)). No durable schema changes here.

`outcome` is `success`,
`success_with_warnings`, or `failed`, and always agrees with `exit_code`.
`success` carries no warnings and `success_with_warnings` carries at least one;
`failed` may also retain non-fatal warnings observed before or alongside the
error.

Per-repository `status` is one of:

| Status | Meaning |
| --- | --- |
| `skipped` | Resolved SHA is already current; no revision download or publication |
| `ref_moved_to_retained_revision` | Resolved SHA is already retained but was not current; `current.json` was atomically moved to it |
| `published` | A new revision was downloaded, verified, and published |
| `completed_with_warnings` | Published, with non-fatal warnings such as `HFDEP001` or supplemental `HFWRN011` |
| `failed` | The repository operation did not complete; publication fields show if a new revision landed before a later retention failure; other repositories may have continued |
| `disabled` | Present in configuration with `enabled = false`; no revision processing |

Supplemental tag/observation capture can refresh independently of revision
processing. Existing statuses and domain exit codes remain unchanged; their
`warnings` can include incomplete capture without implying an absent publication.

A failed result retains planning and completed-transfer facts known before the
failure: its resolved SHA, estimate file count, cache reuse, and
`downloaded_bytes` when the Hub transfer completed before hashing or publication
failed. Run totals sum those per-repository counters across every final status;
downloaded queue-ahead content is therefore reported even when it was not
published in this run.

For sync, `totals.published_bytes` counts the logical bytes in each new
publication completed by this run: the manifest's file sizes, once per path,
including cached content, reused digests, and multiple paths sharing one inode.
It is independent of downloaded bytes, unique-object hashing, and filesystem
allocation. A completed publication still counts if a later cleanup or retention
step fails. Skipped/disabled repositories, moving `current.json` to an already
retained revision, and failures before publication contribute zero. This counter
does not retroactively recount publications completed by an earlier run.

`pruned` is `null` or `{ "commit_sha", "publication_generation", "logical_bytes" }`
describing the revision this repository's successful publication rotated out.

`xet_cache_peak_bytes` is the observed peak of the writer-local Xet transfer
cache. It is a **local disk** measurement, reported because that cache is bounded
by the writer's root filesystem rather than by the archive dataset.

## 7. Verification report

Path: `runs/<YYYYMMDD>T<HHMMSS>Z-<run-id>.json`, written by `verify` with
`command` set accordingly. Verification reports carry the run-report envelope
fields plus:

```json
{
  "findings": [
    {
      "commit_sha": "0123456789abcdef0123456789abcdef01234567",
      "expected": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
      "kind": "digest_mismatch",
      "observed": "5f2c8a1d0b7e4936ac5182d4e7f0913b6c8d5a2f1e0b9c8d7a6f5e4d3c2b1a09",
      "path": "model.safetensors",
      "publication_id": "9f14c0b7a2d4423fa0e6b1c8d95e3f27",
      "repository_id": "organization/model-name",
      "repository_type": "model"
    }
  ],
  "mode": "full",
  "scope": {
    "repositories": 2,
    "revisions": 7,
    "unique_bytes_read": 486123904,
    "unique_objects_read": 14
  },
  "throughput_bytes_per_second": 794000000.0,
  "verification_outcome": "failed"
}
```

`mode` is `new`, `full`, or `revision`. `finding.kind` is one of:

| Kind | Meaning |
| --- | --- |
| `missing` | A manifest path has no file in the publication tree |
| `extra` | The publication tree contains a path the manifest does not list |
| `size_mismatch` | Present, but `st_size` differs from the manifest |
| `digest_mismatch` | Present and correctly sized, but the bytes hash differently |
| `not_regular` | The path exists but is a directory, symlink, device, socket, or FIFO |
| `unreadable` | I/O error reading the object |
| `ref_invalid` | A reference names a missing or inconsistent tree or manifest |
| `manifest_invalid` | A manifest fails schema validation or internal consistency |

Two finding fields are nullable, each for exactly one case.
`finding.publication_id` is `null` only for a `ref_invalid` finding about a
reference that would not parse: such a reference names no publication instance,
so there is none to record, and naming whichever instance the filesystem happens
to hold would assert precisely what the unreadable reference failed to say.
`finding.commit_sha` is `null` only for the narrower case of a `current.json`
that would not parse: a per-SHA reference carries its SHA in its
filename, so even unreadable it still names a revision, but `current.json` names
nothing at all. Such a finding carries `commit_sha: null`,
`publication_id: null`, and no `path`, and the model refuses a null `commit_sha`
in any other shape. Every other finding names the revision and the publication
instance it is about.

A verification failure **never** rewrites the manifest, prunes the revision, or
re-downloads over the evidence (`AD-13`, `AD-18`). It records findings, updates
`catalog/verification.json`, and exits `40`.

Full verification builds its read set from unique `(device, inode)` identity with
`samefile` confirmation, so a blob hardlinked into several revisions is read once.
In copy mode every file is read, because identical expected digests in different
trees are different physical objects.

## 8. Prune plan

Produced by `prune --dry-run` and persisted inside the prune transaction before
any mutation.

```json
{
  "cache_revisions_to_delete": ["0123456789abcdef0123456789abcdef01234567"],
  "current": {
    "commit_sha": "fedcba9876543210fedcba9876543210fedcba98",
    "publication_generation": 6
  },
  "generated_at": "2026-07-24T21:20:00.000000Z",
  "plan_id": "b71d0e4a3c8f42d190a6c5b3e7f18d24",
  "reason": "sixth_unique_revision_published",
  "repository_id": "organization/model-name",
  "repository_type": "model",
  "retained": [
    {"commit_sha": "0123...4567", "publication_generation": 1},
    {"commit_sha": "1234...5678", "publication_generation": 2},
    {"commit_sha": "2345...6789", "publication_generation": 3},
    {"commit_sha": "3456...789a", "publication_generation": 4},
    {"commit_sha": "4567...89ab", "publication_generation": 5},
    {"commit_sha": "fedc...ba98", "publication_generation": 6}
  ],
  "schema_version": 1,
  "selected": {
    "commit_sha": "0123456789abcdef0123456789abcdef01234567",
    "file_count": 14,
    "logical_bytes": 486123904,
    "manifest": "published/manifests/models/organization/model-name/0123.../9f14....json",
    "publication_generation": 1,
    "publication_id": "9f14c0b7a2d4423fa0e6b1c8d95e3f27",
    "tree": "published/repos/models/organization/model-name/revisions/0123.../9f14..."
  },
  "unique_bytes_released_estimate": 486123904
}
```

A plan is valid only if `selected` is the lowest `publication_generation` in
`retained`, is not `current`, and `len(retained)` exceeds
`storage.maximum_revisions`. A plan failing any of these is refused, and all
revisions are retained.

**retention amendment (2026-09-14, decision 102).** The schema-version-1 reason
`sixth_unique_revision_published` is the legacy name for retention beyond the
configured limit, including the default of three and an explicit reduction from
five. It is preserved for existing readers; it does not assert that six
revisions were present. `retained` and `retained_after` record the actual counts.

`unique_bytes_released_estimate` is **logical** and excludes bytes still
hardlinked by another retained revision. It is explicitly an estimate of logical
release: ZFS snapshots may continue to reference the blocks, so physical pool
space may not change at all (the architecture contract).

### 8.1 Repository purge plan

Produced by `purge --dry-run` and persisted in a prune journal before mutation:

```json
{
  "cache_revisions_to_delete": [
    "0123456789abcdef0123456789abcdef01234567"
  ],
  "current": {
    "commit_sha": "0123456789abcdef0123456789abcdef01234567",
    "publication_generation": 1
  },
  "generated_at": "2026-08-15T21:00:00.000000Z",
  "plan_id": "b71d0e4a3c8f42d190a6c5b3e7f18d24",
  "reason": "operator_requested_repository_purge",
  "repository_id": "organization/model-name",
  "repository_type": "model",
  "revisions": [
    {
      "commit_sha": "0123456789abcdef0123456789abcdef01234567",
      "file_count": 2,
      "logical_bytes": 486123904,
      "manifest": "published/manifests/models/organization/model-name/0123.../9f14....json",
      "publication_generation": 1,
      "publication_id": "9f14c0b7a2d4423fa0e6b1c8d95e3f27",
      "tree": "published/repos/models/organization/model-name/revisions/0123.../9f14..."
    }
  ],
  "schema_version": 1,
  "unique_bytes_released_estimate": 486123904
}
```

`revisions` is non-empty, sorted by distinct `publication_generation`, contains
`current` exactly once, and corresponds exactly to
`cache_revisions_to_delete`. The logical estimate equals the sum of selected
revision sizes; hardlinks, compression, and ZFS snapshots make physical space
release deliberately unknowable here. The plan's repository must be absent from
configuration when both dry-run and apply resolve their scope (`AD-20`).

## 9. Audit records

### 9.1 Pruned revision — `audit/pruned/<type>/<org>/<repo>/<sha>/<pid>.prune.json`

Written alongside `<pid>.manifest.json`, which is the pruned revision's original
manifest preserved byte-for-byte. Together they are what remains of a revision
after its bytes are gone: enough to prove what was there and why it went.

| Field | Notes |
| --- | --- |
| `schema_version`, `transaction_id`, `plan_id` | Provenance |
| `repository_id`, `repository_type`, `commit_sha` | Identity |
| `publication_generation`, `publication_id`, `tree` | The instance removed |
| `file_count`, `logical_bytes` | What it contained |
| `pruned_at`, `manifest_archived_at` | Timing |
| `retained_after` | The pairs left after one retention removal, or `[]` after repository purge |
| `reason` | `sixth_unique_revision_published` \| `operator_requested_repository_purge` |

### 9.2 Repair retirement — `audit/repairs/<type>/<org>/<repo>/<sha>/<pid>.retirement.json`

| Field | Notes |
| --- | --- |
| `schema_version`, `transaction_id` | Provenance |
| `repository_id`, `repository_type`, `commit_sha`, `publication_generation` | Identity; the generation is unchanged by repair |
| `retired_publication_id`, `retired_tree` | The instance being replaced |
| `replacement_publication_id`, `replacement_tree` | The verified instance now referenced |
| `retired_at`, `grace_expires_at` | `grace_expires_at = retired_at + repair.retired_instance_grace_hours` |
| `reason` | Stable code plus operator context |
| `evidence` | The findings that justified the repair, copied from the verification report |
| `cleanup` | `{ "state": "pending" \| "completed", "completed_at": ..., "quarantine_path": ... }` |

The retired tree and its original manifest stay at their original locators until
`grace_expires_at`, so an in-flight consumer copy can finish (`AD-13`). After
that, a checkpointed cleanup moves the tree to `.store/quarantine/<txn>/` and the
original manifest here.

## 10. Transaction journal

Path: `.store/transactions/<transaction-id>.json`

The journal records what **has already happened and is durable** — never what the
process intends to do. That is what makes recovery a matter of reading evidence
rather than replaying intentions (`AD-14`).

```json
{
  "archive_id": "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90",
  "checkpoints": [
    {
      "evidence": {
        "path": "published/repos/models/organization/model-name/revisions/0123.../9f14...",
        "file_count": 14
      },
      "name": "revision_tree_renamed",
      "recorded_at": "2026-07-24T20:41:44.310000Z",
      "sequence": 1
    },
    {
      "evidence": {
        "path": "published/manifests/models/organization/model-name/0123.../9f14....json",
        "sha256": "7d2b6f80e1144c1e8a55b0d24f1e9a3c7d2b6f80e1144c1e8a55b0d24f1e9a3c"
      },
      "name": "manifest_published",
      "recorded_at": "2026-07-24T20:41:44.610000Z",
      "sequence": 2
    }
  ],
  "commit_sha": "0123456789abcdef0123456789abcdef01234567",
  "completed_at": null,
  "config_fingerprint": "a1b2c3d4e5f6...",
  "created_at": "2026-07-24T20:38:11.600000Z",
  "error": null,
  "last_checkpoint_at": "2026-07-24T20:41:44.610000Z",
  "operation": "publication",
  "publication_id": "9f14c0b7a2d4423fa0e6b1c8d95e3f27",
  "repository_id": "organization/model-name",
  "repository_type": "model",
  "run_id": "4c1e8a55b0d24f1e9a3c7d2b6f80e114",
  "schema_version": 1,
  "state": "open",
  "transaction_id": "e5f60718293a4b5c6d7e8f90a1b2c3d4"
}
```

| Field | Type | Notes |
| --- | --- | --- |
| `operation` | str | `sync` \| `publication` \| `prune` \| `repair` \| `recovery` |
| `state` | str | `open` \| `committed` \| `failed` \| `needs_operator` |
| `checkpoints` | array | Append-only, `sequence` strictly increasing from 1 |
| `checkpoints[].name` | str | A named boundary from `docs/architecture.md` §7 |
| `checkpoints[].evidence` | object | Archive-relative paths and durable facts that can be re-observed to confirm the checkpoint |
| `error` | object \| null | `{ "code", "message", "at" }`; message is redacted of any secret |

For publication, `staging_built.evidence.reference_comparison` records the
proposed and previous current references, the staged manifest SHA-256 and the two previous
reference digests (`current` and `revision`). Either old digest can be
null when its file was absent. The writer reads at most 64 KiB per reference
for this comparison and holds an oversized reference for inspection. Its
sibling `reference_comparison_version` is 1.
Recovery requires the complete pair and checks both values. Older
journals omit it. Finish or reconcile any interrupted publication with its
original writer version before rolling back to a writer that predates this check.

For single-revision pruning, `plan_persisted.evidence.removal_comparison`
records the selected per-SHA reference, old current, their byte digests and
the selected manifest digest. `removal_comparison_version` is 1. Recovery
compares these values before restoring a reference or clearing a tombstone.
An earlier journal uses its original selection and physical checkpoint evidence.

For repair, `evidence_preserved.evidence.repair_selection_version` is 1.
`repair_selection` captures the selected and current references, their byte
digests, the retired manifest digest and the configured retirement grace.
`staging_built` records `replacement_manifest_sha256`. The final pointer
decision records UTC `retired_at`. The retirement checkpoint records
`grace_expires_at` and the SHA-256 of the original pending record in
`retirement_record_sha256`. Completing cleanup updates only the record's
`cleanup` field and preserves the original manifest in audit.

For an enrolled scoped publication, the run and publication opening checkpoints
carry `prepared_plan_sha256` and `publication_enrollment`. The run preflight
names the previously observed exclusive provider validation. Its journal scan
records `active_scoped_transaction_ids` separately from waiting repairs. The
last publication checkpoint binds `joined_preparation_sha256` to the issuer's
original receipt and `joined_domain_sha256` to the closed payload evidence.
The normal run report records the publication instance and measured byte totals.

Schema-1 preserves the exact successful committed prune sequence produced before
2026-07-27: today's steps1–9 followed by `prune_completed`, with no
`containers_removed`. The compatibility exception requires `state="committed"`,
null error and an actual completion timestamp at or after the last checkpoint;
it grants no new work or mutation authority. Open, failed, needs-operator,
unknown/reordered/other incomplete sequences do not gain this exception. New
writers retain the current complete sequence. See
[decision166](adr/decision-166.md); no serialized field/version changes.

Checkpoint records are **idempotent**: re-recording a checkpoint whose evidence
already holds is a no-op, which is what allows `recover --apply` to be run
repeatedly without harm.

`state = "needs_operator"` is reachable from an unknown journal `schema_version`,
a checkpoint combination that cannot arise from any valid execution, or evidence
that contradicts the filesystem. In that state, automatic recovery stops and
changes nothing (`AD-16`).

## 11. Validation summary

Archive/report models use strict versioned Pydantic validation and the shared
deterministic serializer. Operation receipts/events/result references, scheduled
handles and runtime/release records have independent strict validators and version
checks; runtime/release records are not all VersionedModel subclasses. The
journal-only unknown-top-level-field preservation exception remains explicit.
Golden fixtures detect changed bytes; they do not prove old-reader compatibility.
A shape or validator change requires a deliberate compatibility assessment even
when its version remains 1.

Archive JSON/layout, archive TOML, server/client TOML, HTTP ReadResponse/Envelope,
MCP wire negotiation, MCP metadata projections, API receipt state, scheduled
handles and runtime/release manifests evolve independently. Equal version numbers
do not equate their schemas. Preserve receipts/handles across rollback; absent
old readers cannot prove nonexecution or permit replay. Partial MCP projections
must be fully reconstructed and validated before use as durable artifacts.

The [CLI run-read metadata notice](cli.md#runs-list-and-runs-show) also has an
independent schema. It carries bounded read identity and one opaque page cursor
beside the exact server Envelope; it is neither a durable report nor an operation
receipt. The historical report's policy fingerprint may differ from the current
read wrapper's policy fingerprint.

The [browser build metadata](adr/decision-137.md) has its own strict schema-1
four-field identity: source commit, working-copy state and public build-input
digest. It is an advisory build snapshot, separate from the actual bundle
checksum, protected release index, API identity and all durable archive records.

The [browser wire registry](adr/decision-145.md) is a separate generated build
contract, not a new durable archive version. It reuses public models and precise
projections of the current serializers; stable REST/CLI/MCP bytes are unchanged.
Its audited IR preserves numeric bounds as decimal strings, explicit nullable
unions, required serialized fields, tuple bounds and named semantic checks.
Unsupported schema features or changed unaudited validators fail regeneration.
Generated declarations alone do not validate input: reconstructing runtime
decoders check unknown network data before presentation. Raw integer tokens are
checked before numeric conversion; values outside JavaScript's safe range refuse
without rounding. A domain failure retains its original Envelope and only
separately validated partial payloads. The [API boundary](api.md#browser-wire-boundary)
defines byte/work limits and distinct unavailable/failed/malformed states.

## 12. Recovery report

Path: `runs/<YYYYMMDD>T<HHMMSS>Z-<run-id>.json`, written by `recover --apply`.

The §6 run-report envelope with recovery-specific fields, for the same reason a
verification report is: all three are written to `runs/` and read by the same
operator, so the shared part is one shape.

```json
{
  "application_version": "1.0.0",
  "archive_id": "3f2a1c88-7b40-4a2e-9c1d-0e5b6a7f8d90",
  "command": "recover --apply",
  "completed_at": "2026-07-25T09:14:02.113000Z",
  "config_fingerprint": "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90",
  "errors": [],
  "exit_code": 0,
  "hostname": "hfcachewriter.lab.example.com",
  "huggingface_hub_version": "0.36.0",
  "invocation_mode": "interactive",
  "outcome": "success",
  "python_version": "3.14.6",
  "remediations": [
    {
      "evidence": {
        "quarantine_path": ".store/quarantine/7c1e8a55b0d24f1e9a3c7d2b6f80e114",
        "staging_absent": ".store/staging/7c1e8a55b0d24f1e9a3c7d2b6f80e114"
      },
      "outcome": "applied",
      "reason": "the publication stopped before anything was published, so it rolls back",
      "remedy": "quarantine_staging",
      "transaction_id": "7c1e8a55b0d24f1e9a3c7d2b6f80e114"
    }
  ],
  "run_id": "4c1e8a55b0d24f1e9a3c7d2b6f80e114",
  "schema_version": 1,
  "started_at": "2026-07-25T09:14:01.882000Z",
  "warnings": []
}
```

| Field | Notes |
| --- | --- |
| `remediations[].remedy` | What recovery proposed: `quarantine_staging`, `close_journal`, `wait`, or `operator` |
| `remediations[].outcome` | `applied` when performed, `pending` when deliberately left alone, `blocked` when recovery refused to resolve it |
| `remediations[].evidence` | Re-observable facts, under the §10 key convention: `_path` exists, `_absent` does not |
| `remediations[].transaction_id` | The transaction this entry resolved |

A transaction appears at most once, and the array is sorted by `transaction_id`,
so two runs that did the same work produce the same bytes.

`blocked` is not a failure of recovery. It is recovery correctly refusing to
resolve a state that two valid executions could both have produced
(`docs/architecture.md` §7.9); the run exits `20` and changes nothing.

## 13. Service-private operation control state

This is an independent schema-version-1 control-state family under the configured
local API state directory, default `/var/lib/hfcache/api/`. It is never stored in
`published/`, an archive journal or a derived archive catalog. Its version does
not widen any archive JSON model. The §1 serialization/fsync conventions apply;
the base for its local result references is the service-private state directory.

A receipt is the authoritative admission and idempotency binding. Durable
admission precedes both making work runnable and returning 202. Its principal
is the fixed authenticated credential class, not a token-derived identifier or
individual identity. Only a digest of the idempotency key and a canonical
route/request digest are retained; a raw key, bearer, credential digest/path,
candidate body or replayable command is never written. The admitted archive
UUID/fingerprint and server-generated correlation identify the frozen admission
without changing domain run/report/transaction identities.

### 13.1 Receipt, event and result models

The local files are `<operation_id>.json` for the receipt,
`<operation_id>.result.json` for the terminal Envelope, and a retained `.lock`
inode for control-state serialization. These are flat service-private names;
callers never supply an arbitrary relative path. Every operation ID is a
server-minted 32-character lowercase hexadecimal value independent of domain IDs.
The root directory is owned by the effective service user, mode `0700`; files
are regular single-link service-owned inodes, mode `0600`. Parent directories
must already exist. Components are opened without following symlinks and reads
stay on checked descriptors with bounded bytes and stable inode metadata.

All three models below carry independent `schema_version: 1`, reject unknown
fields and use §1's strict timestamp/digest conventions. The file decoder
requires an explicit integer version, rejects duplicate JSON keys and refuses
unsupported versions rather than guessing from model defaults.

| `OperationReceipt` field | Meaning |
| --- | --- |
| `operation_id` | Server-generated receipt identity and file stem |
| `principal` | Coarse credential class; independent of token value/rotation |
| `key_digest` | Private comparison digest: bearer retains SHA-256 of the validated ASCII key; Basic hashes its versioned stable-subject/key preimage from the [API contract](api.md#admission-idempotency-and-lifecycle). Never exposed by HTTP |
| `request_digest` | SHA-256 of deterministic JSON containing canonical route and validated request mapping |
| `route` | Canonical `/api/v1/` operation route; no query or arbitrary filesystem path |
| `archive_id` | Admitted installed archive UUID |
| `config_fingerprint` | Admitted archive-policy fingerprint; no credentials |
| `state` | Lifecycle state below |
| `created_at`, `updated_at` | Admission and latest durable update times |
| `completed_at` | Null while nonterminal; completion/classification time for succeeded, failed or interrupted |
| `domain_run_id` | Null or existing domain Envelope/run identity; once bound it cannot change, and never becomes the operation ID |
| `transaction_ids` | Distinct domain transaction IDs in reported domain order, initially empty; later updates preserve the existing ordered prefix |
| `result` | Null until succeeded/failed; then the exact `ResultReference` below |
| `events` | Bounded retained suffix of sequenced sanitized events, initially empty |
| `next_event_sequence` | Next monotonically increasing sequence, initially `1` |

`OperationEvent` contains `sequence` (positive integer), `at` (UTC timestamp),
`kind` (bounded lowercase application identifier) and sanitized `message`.
Sequences are contiguous within the retained suffix; dropping its oldest entry
never renumbers the remainder. The complete serialized event, including its
metadata, must fit the configured byte ceiling. An oversized event is refused,
not silently truncated into misleading evidence.

`ResultReference` contains `operation_id`, lowercase `sha256` and positive
`bytes`, binding one result file to the same receipt. Write/fsync the sanitized
exact schema-1 Envelope before replacing the receipt with terminal state and its
reference. The result's run ID must equal `domain_run_id`; zero exit belongs to
`succeeded`, nonzero to `failed`. Fetch verifies identity, byte count, digest and
Envelope coherence before returning it. A result without its corresponding valid
receipt is unexplained state, never proof of completion or deletion authority.

### 13.2 Lifecycle and retention

States are `queued`, `waiting_lock`, `running`, `succeeded`, `failed` and
`interrupted`. A terminal success/failure retains the exact schema-1 Envelope;
an interrupted operation has uncertain execution outcome and must not fabricate
one. Sequenced bounded events are sanitized application evidence, never raw
journald output. Reading any of this state cannot execute a domain command.

| Current state | Permitted next states |
| --- | --- |
| `queued` | `waiting_lock`, `running`, `failed`, `interrupted` |
| `waiting_lock` | `running`, `failed`, `interrupted` |
| `running` | `succeeded`, `failed`, `interrupted` |
| `succeeded`, `failed`, `interrupted` | None |

A failed pre-execution admission may therefore become `failed` with its exact
failure Envelope without claiming domain work ran. Completion timestamps and
result presence must agree with state; invalid transitions are refused. The
receipt is observation authority, not an executable state-machine graph.

Known-version models reject unknown fields. Unknown-version, malformed, unsafe
and unexplained records are preserved and block new admission; healthy records
can still be observed by validated ID. In-memory indexes are derived only from
receipts, never from archive journals. Restart does not make an existing queued/running record runnable. Store opening itself performs no replay/classification. The runner first
reconciles exact surviving verifier state and durable outcome, then explicitly
classifies unresolved nonterminal records interrupted. A retained `running` label alone is not proof of liveness.

**bounded runner and private verifier execution amendment (2026-10-17, decision 115).** The runner now owns
reconcile-before-interruption without replay. Its queue deadline and callable
work remain in memory; no executable request or restart queue is added to this
schema. The separate verifier uses the same receipt/event/reference family under
its own private local root. Its trusted internal admission preserves the exact
API operation ID and uses that ID for private deduplication; the original client
key is never forwarded. Its service-principal class is internal execution
metadata, while the API receipt retains the authenticated submitter class.
Exact terminal Envelopes bridge daemon observation loss without changing domain
report identity. No field, enum or archive schema is widened by this reuse.
Unavailable or unsafe private status leaves an active API receipt intact and
execution admission closed across restarts. Only trusted missing/interrupted
worker evidence permits parent interruption; a transport failure is never proof
that the executor ended. This keeps uncertainty visible without adding a new
durable state enum or weakening the retained-history rule.

Configuration application receipts and private outcomes are conservatively
retained; they do not expire or get evicted to make room. For other operations,
only validated application-owned terminal success/failure history may expire
after the configured retention period (default 30 days). Unexpired bindings
cannot be evicted to satisfy a count cap. Nonterminal, interrupted, malformed,
unknown-version and ambiguous records never expire automatically. Full count or
byte budgets refuse admission; history loss is uncertainty, not nonexecution.

Compatibility is independent of archive format compatibility: a binary predating
this family has no operation-history reader and must not be used to decide a
lost submission's outcome. Preserve the state directory through rollback and
consult it with a compatible server before retrying. Absent predecessor commands/readers are not successful old-format reads or proof
of nonexecution. See [rollback](deployment-centos-stream-10.md#rollback-compatibility)
and [receipt rationale](adr/decision-114.md).

### 13.3 Original-intent dispositions schema 1

This independent local family leaves existing receipt/event/result schema 1
unchanged. Fixed `intent-dispositions.json`
lives in the API operation store, under its original flock, service ownership,
0700 parent and no-follow regular single-link 0600 file rules. It has exactly
`schema_version:1`, `archive_id` and `entries`. Each entry has exactly:

| Field | Constraint |
| --- | --- |
| `disposition_id` | Server-minted lowercase32hex; distinct across entries |
| `principal`, `key_digest` | Existing credential class and unchanged namespaced SHA256 digest; never raw keys or credentials |
| `state` | `not_admitted` or `retired_unknown` |
| `route`, `request_digest` | Canonical supported route and SHA256 for a validated fresh refusal; both null for key-wide unknown retirement |
| `created_at` | Server UTC microsecond timestamp |
| `reason` | Closed refusal reason from the [protocol](job-recovery.md#durable-key-closure), otherwise null |
| `review` | Initially null for refusal; bounded exact review evidence for retirement, including a later reviewed historical retirement of a refused key |

Entries sort by `(principal,key_digest)` and never expire. Original fields are
immutable. The sole monotonic update fills a refusal's null `review` once after
the full exclusive historical review; it preserves the original refusal and
permanently adds reviewed retirement evidence. No review may be replaced or
cleared. A reviewed refusal projects as `retired_unknown` using its review
ID/observed time/digest and null route/reason; its durable state and original
refusal fields remain `not_admitted`. Reject
duplicate namespace/key or IDs and contradictory receipt/fence bindings. Bound
the complete file to 1 MiB and 1024 entries, each review to 4096 encoded bytes.
Account this file within the existing operation-store byte budget as well.
`review` contains exactly `schema_version:1`, `review_id` (lowercase32hex),
`observed_at`, `deployment_sha256`, `policy_sha256`, `receipt_set_sha256`,
`worker_state_sha256`, `helper_effects_sha256`, `instances_sha256`,
`intent_lock:{device,inode}`, `archive_lock:{device,inode}` and `sha256` of the
canonical review mapping excluding its own digest. IDs/digests use existing
grammars; device/inode are nonnegative strict integers. Instance evidence hashes
bind exact API/worker/helper identities, not caller-supplied assertions. The
review authority is live exclusive interlock ownership, not this saved digest.
No replayable payload or protected configuration bytes are retained.

The public intent projection has exactly `schema_version:1`, `archive_id`,
`state`, nullable `operation` and nullable `disposition`. State `admitted`
requires the existing OperationView and null disposition; `not_admitted` and
`retired_unknown` require null operation and a matching disposition projection;
`unknown` requires both null. Disposition exposes only `disposition_id`, `state`,
`archive_id`, nullable `route`, `created_at`, nullable `reason` and nullable
`review_sha256`. Unknown fields/coercion/versions and inconsistent nulls refuse.
Receipt fingerprints remain on admitted receipts; current readiness does not
rewrite them. Bound intent and readiness responses to 64 KiB and charge existing
metadata work. This family adds no receipt state or archive format.

Only an explicit offline release-installer activation step provisions the empty
file. Normal effect readiness requires it and never recreates missing authority.
A safely pinned store may serve compatible exact-ID observations in degraded
mode with admission/review closed; unsafe parent/store-lock opening refuses
startup for protected operator review. Preserve
unsafe/future/partial state and refuse admission/retirement. An atomic update
uses the common serializer, sibling fsync/rename/parent-fsync under the store
flock. Capacity refuses fresh work; no cleanup/compaction removes entries.
Release 0.3.1 from `c23abba45f8967d058983043b96843bef62e899a` rejects this unknown
filename in `_scan` (lookup/list/admit/expire) even when empty; its compatible
exact-ID receipt/result reader remains usable. Preserve the file through
rollback and retain a binary capable of enforcing it before reopening admission.

## 14. Scheduled client observation handle

This private local format is independent of archive schemas, API receipts and
client TOML. It preserves observation across scheduled-client restarts, never
queued execution intent. Only fixed `sync` or `verify-full` is permitted; there
is no arbitrary route, request body, credential, token digest, policy fingerprint
or stored domain result. [Decision 121](adr/decision-121.md) records the reason.

| Field | Strict schema-1 value |
| --- | --- |
| `schema_version` | Explicit integer `1`; reject omission, bool/coercion and future versions |
| `command` | `sync` or `verify-full` |
| `endpoint` | `unix:` plus canonical absolute selected socket path, or normalized configured API URL without trailing slash and with prefix retained |
| `archive_id` | Explicit expected canonical archive UUID from scheduled client configuration |
| `principal` | Fixed `rest-writer` namespace; no token/digest binding |
| `idempotency_key` | Generated safe 32-character lowercase hexadecimal key |
| `operation_id` | Null before usable admission, otherwise exact 32-character lowercase hexadecimal ID |

All absolute state-path components are opened without following links, owned by
root or the effective UID, and refuse writable ancestors unless sticky. The final
state-directory component is euid-owned `0700`.
`pending.json` is an euid-owned `0600` regular single-link file, at most 4096
bytes; strict bounded JSON rejects unknown/duplicate fields and unsafe/racing
files. Persist through exclusive `.pending-<32hex>.tmp`, file fsync, atomic rename
and directory fsync. Unexplained temporary evidence remains and blocks resumption.
If a pending file vanishes after inventory, refuse instead of treating the
invocation as fresh.
The retained `.lock` is an euid-owned `0600` empty single-link regular inode;
nonblocking flock covers observation through exact result and completion fsync.
Never remove the lock. No key is transmitted until its handle is durable.
Persist a validated acknowledged operation ID before further observation.

A fresh invocation without a handle may persist one key and send one fixed POST.
Any existing handle permits only authenticated lookup or exact-ID observation,
even after a crash between key fsync and POST. Do not infer nonexecution from
missing remote history, absent ID or expired receipts. Unknown/malformed/future/
mismatched local state is preserved with HFAPI014 / exit 20. Missing explicit
expected archive UUID is also HFAPI014 before HTTP or state allocation. Connectivity and
uncertain POST retain HFAPI019/020, and remote missing/interrupted outcomes retain
HFAPI013/015. No automatic POST replay or new key after uncertainty.

Repeated finite observation windows keep the oneshot active until the exact
terminal Envelope/exit is available. Only that validated terminal evidence permits
owned pending-handle unlink and directory fsync. Same-class token rotation can
recover; changing endpoint/archive/class refuses. Preserve unresolved state on
upgrade/rollback. The compatibility drill must use actual old/current binaries
on throwaway handles; unsupported old behavior never proves nonexecution.

Golden evidence: [scheduled-observation.json](../tests/fixtures/schemas/private/scheduled-observation.json)
and [private handle tests](../tests/unit/test_scheduled_client.py). The format's
version is independent of archive `SCHEMA_VERSION` / `VersionedModel`.
Older releases without scheduled observer support cannot resolve retained handles.
Current readers accept supported schema 1 and refuse future versions without
changing their bytes; retain compatible observation before deliberate retry.

## 15. Rootless runtime deployment profile

The selected release's rendered/runtime.json is independent schema 1, separate
from archive JSON, API receipts and scheduled observation state. The helper pins
its physical release root; inside containers the same selected rendered tree is
read-only at /etc/hfcache/containers. No static /etc profile overrides selection.
[Rootless profile](containers.md#protected-runtime-profile) and
[decision 127](adr/decision-127.md) require exactly schema_version,
service_uid, service_gid, app_image and caddy_image: explicit integer version 1,
positive matching host IDs and exact immutable sha256 image IDs. Fixed helper
role paths/options/secret references are not manifest-supplied execution authority.
The non-secret profile is staged root-owned 0644; the loader requires root
ownership, no group/other writes, a bounded single-link regular no-follow
descriptor, duplicate-free JSON and stable metadata. Caller/runtime-directory
checks fail closed. Release artifact identity has a separate protected manifest;
its settled format/compatibility evidence is recorded with the implementation.
No archive durable format or operation replay rule changes. Installed acceptance
is separately scoped by [deployment guide](deployment-centos-stream-10.md).


## 16. Rootless release manifest and artifact index

These independent deployment records (manifest 1/2, index 1) are separate from runtime.json,
archive JSON and service receipts. [Installer](../scripts/install-container-release.py)
uses duplicate-free/nonfinite-refusing bounded JSON and descriptor-pinned local
no-follow reads with stable metadata excluding access time. Root-protected input
must be a single-link regular file, at most 8 MiB; copied artifacts are bounded
to 16 MiB each. Invalid/future/unknown data refuses without cleanup or activation.

Legacy container-release.json schema 1 has exactly these fields; schema 2 adds
`archive_mode` and `release_id` as specified below:

| Field | Requirement |
| --- | --- |
| schema_version | Explicit integer 1 |
| version | Three decimal components separated by dots |
| hostname | Bounded ASCII letters/digits/dots/hyphens, first/last alphanumeric |
| service_uid, service_gid | Positive integer host IDs |
| app_image, caddy_image | Exact sha256: plus 64 lowercase hex image IDs |
| source_commit | 40 lowercase hex source commit |
| wheel_sha256 | 64 lowercase hex exact wheel hash |
| files | Required source path→SHA-256 map, at most 1,000 non-UI entries plus 4,097 `ui/` entries |

Source paths are canonical relative POSIX paths, without escape/control/backslash/
symlink or reserved rendered/index/release destinations. The required helper/unit/
template set and fixed renderer remain installer policy; no executable/engine
options or secret values come from arbitrary manifest fields.

The additional UI entries permit the complete separately bounded 4,096-member
artifact and its manifest. They do not enlarge non-UI source admission. The
optional indexed `packaging/containers/web.toml` has exactly `schema_version`
(integer `1`), `enabled` (boolean `true`) and `manifest_sha256` (lowercase SHA256);
it is at most 4 KiB. Explicit disabled input has exactly `schema_version = 1`
and `enabled = false`, without a digest. Enabled input additionally requires the
indexed `scripts/web-release.py` matching the trusted installer and the exact
clean source/version/member closure under `ui/`. Unknown fields, incomplete or
changed bytes refuse before staging/rendering. See
[optional web release input](containers.md#optional-web-release-input).

artifact-index.json has exactly schema_version (integer 1) and files (relative
path→64-lowercase-hex SHA-256). Its exhaustive map covers copied sources,
container-release.json and rendered units/config/runtime/default+derived seccomp/
provenance, excluding only the index itself. Unknown files, links or directories
are retained and refuse selection. Stage fsyncs files/directories before atomic
rename and parent fsync. Switch revalidates original source hashes, the entire
index and recomputed rendering under the held original local flock, then atomically
changes current and fsyncs its parent. If rename succeeded but directory fsync
fails, exit 20 preserves the new selector and both trees; inspect before retry,
without automatic rollback/cleanup or a false unchanged-state claim. A hash is
artifact identity, not credentials or proof of domain outcome. No automatic cleanup, runtime activation, NAS write or archive schema
migration follows from these formats.

Fixed root-owned libexec/system/user-unit links must point through current to
indexed files; missing, copied or drifted bindings refuse selection. Provisioning
and both-manager reload remain separate guarded operations. The selected physical
rendered profile/config/worker policy and helper must govern actual execution
together; changing a symlink while retaining an unrelated runtime copy is invalid.

## 17. Supplemental discovery records

Independently versioned schema-1 families use the existing strict JSON,
ordering, timestamp, digest and atomic-file conventions. See [discovery](discovery.md)
for field bounds, exact identity, historical authority, coverage and query payloads.
`RepositoryTagSnapshot` contains `kind`, `schema_version`, `archive_id`,
`repository_type`, `repository_id`, `tags`, `observed_at`, `curation_fingerprint`
and `source=installed_config`. `PublicationObservation` contains exact repository,
SHA/publication/generation, manifest locator/digest, extractor identity/time/status,
attributed sources, model variants/dataset declarations and diagnostics. They do
not widen any existing manifest/ref/report/catalog or read-wrapper schema.

The optional `published/metadata/` namespace may be added after initialized writer
preflight. Every record is an independent atomic replacement (decision 133), never
a multi-file transaction. Prior malformed, future-version or unsafe canonical files
are preserved and refuse replacement. Missing metadata means unknown coverage;
selected corrupt metadata refuses. Only `<canonical-name>.tmp-<16 lowercase hex digits>` siblings are ignored by
reads and preserved; unknown sibling names are refused. Historical labels require backup; observations
are rebuildable without changing old evidence. New config/layout/operation kinds
require actual old-binary compatibility drills before claiming rollback support.

### 17.1 Exact record fields and bounds

All objects reject extra fields and coercions. Existing canonical UUID/SHA/digest,
repository type/ID, publication ID, positive generation and UTC timestamp types
apply. All array limits apply before duplicate elimination. Records are bounded
by 16 MiB encoded JSON, depth 32 and 100,000 structural tokens/nodes before
untrusted container allocation; no individual source metadata file can exceed the
extractor limits in discovery. Nullable fields are explicit nulls, never omitted.

| Object | Exact fields |
| --- | --- |
| Tag snapshot | `schema_version: 1`, `kind: repository_tag_snapshot`, `archive_id: UUID`, `repository_type: model / dataset`, `repository_id: ID`, `tags: canonical tag[0..64]`, `observed_at: timestamp`, `curation_fingerprint: SHA256`, `source: installed_config` |
| Publication observation | `schema_version: 1`, `kind: publication_observation`, `archive_id: UUID`, `repository_type: model / dataset`, `repository_id: ID`, `commit_sha: SHA`, `publication_id: ID`, `publication_generation: positive integer`, `manifest_path: archive-relative locator`, `manifest_digest: SHA256`, `extractor_version: bounded identifier`, `observed_at: timestamp`, `status: complete / partial / unsupported / failed`, `sources: Source[0..4096]`, `variants: Variant[0..4096]`, `dataset_formats: identifier[0..64]`, `diagnostics: safe string[0..64]` |
| Source | `path: manifest member`, `sha256: manifest expected SHA256`, `field: task / language / license / base_model / upstream_tags / dataset_config / dataset_split / dataset_feature / format`, `values: string[0..64]`, `evidence: declaration / header / filename` |
| Variant member | `path: manifest member`, `size_bytes: nonnegative integer` |
| Variant | `variant_id: SHA256`, `format: identifier`, `encoding: nullable identifier`, `quantization: nullable identifier`, `quantization_method: nullable identifier`, `bits: nullable integer 1..64`, `group_size: nullable positive integer`, `role: primary / adapter / projector / auxiliary / unknown`, `members: member[1..4096]`, `total_bytes: nullable nonnegative integer`, `completeness: complete / incomplete / unknown`, `evidence: header / declaration / filename`, `source_paths: manifest member[1..64]`, `diagnostics: safe string[0..64]` |

Scoped AWQ/GPTQ observations use declaration evidence, independent
`safetensors`/`pytorch_bin` format and nullable scheme/encoding. Per-column producer
`group_size=-1` becomes null with diagnostic `per_column_group_size`; missing group
size remains null with `group_size_unknown`. No runtime defaults or unquantized
claim are inferred from absence. See [supported layouts](discovery.md#supported-scoped-weight-declarations).

Identifiers are ASCII strings of at most 64 characters; safe diagnostic strings
are at most 512 characters; source scalar values are at most 2048 characters.
Manifest member paths use the existing safe relative repository path grammar.
Sources order by `(path, field, evidence)`; variants by variant ID; members and
source paths by path; dataset formats/diagnostics/values are sorted unique arrays.
Model observations have no dataset formats. Dataset observations have no variants.
Variant IDs hash compact sorted-key UTF-8 JSON with `extractor_version` and
`members` (path/size objects sorted by path), using SHA-256. They are scoped by
exact publication identity in their enclosing observation. All source/member
paths and expected sizes/digests must agree with the authoritative
manifest. Every read also checks archive/repository/SHA/publication/generation and
manifest identity. A total member-work ceiling applies across variants.

### 17.2 Catalog payloads

New strict schema-1 payloads fit inside existing unmodified result/read wrappers.
Every payload includes `schema_version: 1`, `catalog_identity: SHA256`, and
`coverage`. Coverage contains nonnegative counts `repositories`, `tags_known`,
`tags_unknown`, `publications`, `usable`, `partial`, `unsupported`, `failed`,
`missing`, and boolean `technical_required`, `incomplete`; publication states sum
to publication count. Counts cover the scoped candidate set before pagination.

Search adds `total_matches` and bounded `entries`. Each entry has
`repository_type`, `repository_id`, `tags`, `tag_origin` (configured, last_observed,
unknown), nullable `tag_observed_at`, nullable `curation_fingerprint`, booleans
`configured`, nullable boolean `enabled` (unmanaged is null), `archived`,
`matching_variant_count`, nullable
`representative_variant`, and `dataset_formats`. A publication-qualified variant
wraps `commit_sha`, `publication_id`, `publication_generation` and `variant`.
Detail adds one `entry` and bounded `observations` (at most 64), with no nested
variant collection. Each observation summary contains `commit_sha`,
`publication_id`, `publication_generation`, `extractor_version`, `observed_at`,
`status`, `sources`, `dataset_formats` and `diagnostics`, with record bounds above.
Exact selectors constrain these summaries too; missing observations are coverage,
never fabricated summaries. Aggregate source/wire bounds refuse oversized detail
rather than silently omitting declarations. Variant pages add
`total_matches` and bounded publication-qualified `entries`. Facet pages add
`facet`, `total_matches` and bounded entries with `value` and `repository_count`.
Collection limits and cursors stay in the transport's existing page contract;
new payload identity binds all relevant visible rows and coverage. Opaque source
curation fingerprints are withheld as null in read projections; durable snapshots
retain them. Identity hashes only the sanitized visible policy and projection,
never a raw digest derived from suppressed labels or membership. Incomplete
coverage is explicit even when known `total_matches` is zero. No new fields are
added to old inventory payloads or strict read wrappers.

### 17.3 Offline refresh result

The typed `catalog refresh` service payload uses independent strict schema 1
inside the existing Envelope. Writer-only keyed REST admission uses
`/api/v1/catalog/refreshes`, with command `catalog refresh`. The canonical route
discriminates this operation kind without changing existing receipt, result
reference or Envelope fields/versions. Explicit older client route allowlists may
refuse it; preserve control evidence and drain executors before rollback.
Fields are `schema_version`, `archive_id`, `state`, `revision_scope`, `tags`,
`technical`, `curation_fingerprint`, `curation_observed_at`, `counts` and
`repositories`. The curation identity/time describe the actual installed source
read under the lock, even when tag output is disabled. They do not claim that a
failed write persisted a snapshot.

`state` is `complete` when all requested work completed or was intentionally
skipped without warning/error; `partial` when warnings/errors coexist with at
least one written record; otherwise `failed`. Complete processing of an
unpublished repository can explicitly skip technical work without claiming
technical availability. Every count agrees with the per-record rows.

Repository rows are unique and sorted by `(repository_type, repository_id)`, with
`tag_status` (captured, not_requested, skipped_unconfigured, failed),
`technical_status` (complete, incomplete, failed, not_requested,
skipped_unpublished), `publications`, and sorted unique `warnings`/`errors` code
arrays (at most eight codes each). Technical attempts sort by generation/SHA.
Each includes `commit_sha`, `publication_id`, `publication_generation`,
`write_status` (written or failed), nullable `observation_status`, `observed_at`,
`manifest_digest`, and `error_code`. A written record requires exact observation
identity and no error; a failed write has an error and no claimed recorded
observation. Written partial/unsupported/failed observations are successful record
writes with incomplete interpretation and `HFWRN011`.

Counts are `repositories`, `snapshots_written`, `observations_written`,
`records_failed`, `technical_incomplete` and `technical_skipped`.
`technical_incomplete` counts attempted publications without a written complete
observation, including failed writes. Limits are 256 repositories, 512 publication
attempts and 1 MiB serialized result, reserved before the first mutation using
bounded identifiers, fixed statuses/codes and actual generation widths. Aggregate
scope/result exhaustion refuses; it never returns a truncated success. Ordinary
classified failure envelopes remain valid when scope cannot be established.

`technical=true` additionally captures independent §18.1 cards. These fields and
counts retain their original observation/snapshot meanings: card writes and
failures add no publication rows, observation writes or failed-record counts.
Card failures add bounded `HFWRN011`; the aggregate state uses the same rule
above, based on the existing observation/snapshot write counts. A complete
structured observation can coexist with a card warning and partial refresh.

### Observed compatibility of supplemental records

The two supplemental record families have independent schema-1 versions; no old
manifest, reference, report, journal, receipt or wrapper version changes. Actual
installed pre-feature targets parse all 17 unchanged old goldens. Their strict
config/client allowlists can still refuse the new tags field and refresh route.
The old initialization inspector flags the optional directory, while ordinary
inventory and generic stored terminal Envelopes remain readable. Preserve records
and control history, validate actual target behavior and follow
[discovery rollback](discovery.md#guarded-rollback-and-backup); a stable version
number alone does not establish compatibility.

<a id="18-web-ui-and-administration-design-records"></a>

## 18. Web UI and administration records

RepositoryCard writer capture and read projections, protected host/configuration
exchanges, static manifest/bootstrap and administrator records are independent
formats. They leave existing archive durable formats unchanged. The browser
renders the card GET's independent read projection. Deployment prerequisites and
old-reader compatibility limits are in the
[migration guide](web-ui/migration-and-rollback.md#compatibility-and-backups).
The independent card/helper/static/bootstrap
families below must each validate their own strict integer version, reject
unknown fields/duplicate JSON keys/coercions, enforce bounds before allocation
and preserve unsupported/unsafe existing evidence. Version equality alone does
not establish installed compatibility. See decisions [140](adr/decision-140.md),
[141](adr/decision-141.md), [142](adr/decision-142.md),
[143](adr/decision-143.md) and [UI availability](web-ui/README.md).

### 18.1 RepositoryCard schema 1

Path: `published/metadata/cards/<type>/<namespace>/<name>/<sha>/<publication_id>.json`.
Type uses plural `models`/`datasets`; identities use existing grammars.
`source_path` is a repository-relative manifest member key, distinct from the
archive-relative `manifest_path`; neither grants a browser payload locator.
Serialization follows §1 and never modifies old manifests, references or observations.

| Field | Type/constraint |
| --- | --- |
| `schema_version`, `kind` | Integer `1`; literal `repository_card` |
| `archive_id` | Canonical archive UUID |
| `repository_type`, `repository_id` | `model`/`dataset` and validated namespace/name |
| `commit_sha`, `publication_id`, `publication_generation` | Exact full lowercase SHA, 32-hex publication and existing generation grammar |
| `manifest_path`, `manifest_digest` | Canonical archive-relative manifest locator and SHA-256 of exact manifest bytes |
| `source_path`, `expected_source_sha256` | `README.md` and manifest-expected source digest; both null only for absent README |
| `captured_at` | UTC microsecond timestamp |
| `presentation_version` | Literal `markdown-1` |
| `state` | `present`, `absent`, `unsupported`, `oversize`, `unsafe`, `failed` |
| `markdown`, `presentation_sha256` | Sanitized inert source and SHA-256 of its UTF-8 bytes only when present; otherwise both null |
| `diagnostics` | Sorted unique fixed codes below, no rejected source fragments or raw exceptions |

Diagnostic vocabulary: `readme_absent`, `source_oversize`, `presentation_oversize`,
`source_digest_mismatch`, `source_changed`, `invalid_utf8`, `unsupported_markdown`,
`unsafe_content`, `secret_suppressed`, `work_limit`, `read_failed`. At most eleven
diagnostics fit one record. Present requires Markdown (including valid empty
text) and its matching digest; every non-present state withholds both. Absent
requires null source identity; other states bind the manifest-listed README even
when capture fails. All identities/generation/manifest/source digests must agree
with authoritative retained metadata before a card is served or replaced.

Raw source is at most 1 MiB. Presentation UTF-8 bytes and its serialized JSON
string, including its quotes and JSON escaping, are each at most 1 MiB; the
canonical whole record is at most 2 MiB. Encoding uses UTF-8 and the JSON-string
bound uses `ensure_ascii=False`. Shared writer limits remain 64 MiB actual reads,
eight million work steps, 4096 record attempts and 128 MiB aggregate serialized
writes. Failed source reads and capture/write attempts consume these budgets.
Bounded source SHA comparison is README provenance only, never a
verification result. Writer no-follow identity checks and atomic replace/fsync
follow the existing supplemental boundary; unknown/unsafe evidence remains.
Present bodies also revalidate the same `markdown-1` grammar and current
registered/recognized secret absence before read or replacement, under the shared
work budget. A matching presentation digest alone does not make active or unsafe
source acceptable. Revalidation must leave the sanitized source unchanged.

#### Card read projection schema 1

`RepositoryCardRead` is a strict independent public projection in the existing
read wrapper's flat `envelope.data`, with command `card read`. Its fields have
the same names and identity grammar as the durable card table above. It adds
state `not_captured` for an absent adjunct of an otherwise authorized exact
retained publication, without creating a synthetic durable record.

| Field group | Read projection rule |
| --- | --- |
| `schema_version`, `kind` | Explicit integer1 and `repository_card` |
| Archive/repository/commit/publication/generation/manifest identity | Required and bound to the exact requested retained publication, including when not captured |
| `source_path`, `expected_source_sha256` | Exact manifest README identity, or both null if no root README is listed; this also applies to `not_captured` |
| `state` | Six durable states above, plus `not_captured` |
| `captured_at`, `presentation_version` | Null only for `not_captured`; otherwise actual captured timestamp and `markdown-1` |
| `markdown`, `presentation_sha256` | Present only for `present`, with the matching UTF-8 digest; otherwise both null |
| `diagnostics` | Same sorted unique fixed vocabulary; empty for `not_captured` |

An empty present string is valid. A missing adjunct and a captured absent README
are different observations even if both have null source identity. No timestamp,
presentation version or warning is invented for not-captured coverage. Invalid
schema, identity, presentation or bounds is a classified error, not another card
state. Missing/pruned/purged/repaired-away exact publication returns HTTP404,
never a fallback to current, another publication or an orphan adjunct.

The projection retains the1MiB UTF-8 and JSON-string presentation limits. Its
complete encoded HTTP response is at most2MiB and must also fit configured
`max_response_bytes` before headers. The server revalidates present source grammar
and current secret absence without changing retained bytes. Browser decoding
checks structural/state/byte and exact request identity rules; the typed client
additionally verifies present-body SHA-256 with WebCrypto before exposing it.
No unsanitized payload or HTML representation is authorized. See
[API effects](api.md#new-presentation-and-host-bounds),
[discovery](discovery.md#repository-card-design) and the
[read guide](web-ui/readme-cards.md#read-one-exact-publication).

### 18.2 Private helper protocol and outcomes

The protected helper supports `status`, editable `config-read`, read-only
`config-prepare`, fixed `config-apply` and read-only `config-outcome`, plus the
fixed host-action operations listed below. Protocol 1 exact framing,
kernel credentials/original peer pidfd, protected address binding, independent
deployment/policy schemas and inspection budgets are specified in the
[host contract](host-administration.md). The revision key is a separately
provisioned fixed32-byte root-owned0600 file, never created by a read. Current
`config-read` returns the strict nonsecret editable projection described below
with its configured `archive_id` and opaque full-byte `base_revision`.
Its body is either legacy `{}` or exactly `{expected_archive_id,expected_archive_root}`.
The API always supplies both immutable lifespan values. These strict comparison
values must match the fresh protected binding; the root never selects a path for
I/O. Status, permission and tuple refusal order follows the host contract.
`config-prepare` is also implemented as read-only reconstruction: its body is
exactly `{base_revision,edits}`; its private response is `{schema_version,
archive_id,base_revision,candidate_revision,candidate,editable,required_selectors}`.
Candidate text stays private to the API/helper exchange and never enters public
responses or generic receipts. `candidate_revision` is a domain-separated HMAC
over the exact base identity and reconstructed bytes. Stale bases yield the closed
`config-conflict` denial; unknown/mixed/coercive edits refuse. Unregistered opcodes
are denied. Non-persisting preparation uses pinned capture and bracketed exact
revalidation; persistent staging/application retains the original configuration
lock. See [decision153](adr/decision-153.md) and [decision154](adr/decision-154.md).

Protocol schema 1 is length-prefixed UTF-8 JSON, at most 2 MiB per encoded frame,
one request per connection, finite deadline and no descriptor passing. Request
fields are `schema_version`, `request_id`, `operation`, strict operation-specific
`body`; response binds the same identity and closed outcome. Operations are
`status`, `intent-review`, `config-read`, `config-prepare`, `config-apply`,
`config-outcome`, `schedule-validate`, `schedule-change`, `schedule-outcome`,
`observer-status`, `observer-stop`, `observer-outcome` and `journal-read`.
No operation accepts caller-selected path/command/unit/manager/UID/credential.
Preparation sends managed edits and opaque base token, never a maximal raw
base/candidate pair; helper reconstructs privately. Every encoded response is
independently bounded even when its candidate text satisfies the 1 MiB raw limit.

Private configuration application schema1 state is independent of archive JSON
and generic API receipts. Fixed same-filesystem
`/etc/hfcache/.configuration-applications/<operation-id>/` directories are
root0700; bounded new metadata/material files are root0600, NOFOLLOW and
single-link. Only the retained original predecessor/previous-backup inodes keep
exact0640 root:hfcache metadata and full SID inside the private directory.
A separate HMAC domain with the existing protected key authenticates canonical
state independently of current policy/deployment. Each record retains original
binding hashes, archive/target, request/preview and exact material identities.
No key or TOML document enters a public or generic operation record.

Under the original `.configuration.lock` inode/flock, enforce64 retained
operations/16MiB before mutation. First durably publish root0600
`.configuration.pending` as authenticated minimal original-ID/request-digest
intent. Only then create the operation workspace and persist full private intent
and base/candidate, before fixed candidate/backup effects. Even a crash during
the first private write therefore blocks legacy writers. Matching marker-only
history reads `unknown`/`pending=true`; neither a partial marker nor a missing
workspace permits replay, repair or cleanup.
Phases are `intent`, `staged`, `backup_ready`, `install_intent`, `installed`,
`confirmed`, with explicit file/parent fsync boundaries. Preserve previous known
confirmed backups and the exchanged original predecessor with NOREPLACE moves;
unknown candidate/backup evidence refuses. Remove only the authenticated current
pending marker after durable confirmed state and parent fsync. No reader clears
it or repairs, replays, rolls back or evicts uncertainty. A surviving marker
blocks new writers even if its record is confirmed.

The public schema1 `ConfigApplicationOutcome` has exactly nine required fields:
`schema_version`, `archive_id`, `operation_id`, `request_digest`, `base_revision`,
`candidate_revision`, `config_fingerprint`, `state`, `pending`. The three revision/
fingerprint identities are nullable together, and mandatory for every state
except `unknown`. Its states are `staged`, `unchanged`, `installed_unconfirmed`,
`confirmed`, `conflict`, `unknown`; `pending` is a strict boolean. Missing history
is `unknown`, never proof of nonexecution. Exact disk evidence can classify an
interruption but cannot promote it to confirmed. Authenticated historical
confirmation survives later legitimate edits. See the
[API application contract](api.md#guarded-configuration-application-and-original-outcomes).

### 18.3 Web release manifest and UI bootstrap

The artifact requires schema1 and the bootstrap requires independent schema2, validated by
strict frozen `Ui*` models. Every declared field is required, including explicit
`null`; unknown fields, boolean/string version coercion and unsupported versions
refuse. They use §1's canonical JSON serialization. Their
[manifest golden](../tests/fixtures/schemas/ui-asset-manifest.json) and
[bootstrap golden](../tests/fixtures/schemas/ui-bootstrap.json) are inert schema
examples, not release artifacts or evidence of a connected archive.

The release `manifest.json` has exactly these fields:

| Field | Contract |
| --- | --- |
| `schema_version` / `kind` | Integer `1` / `hfcache_web_assets` |
| `build` | Required build metadata described below |
| `entrypoint` | `index.html` |
| `meta_identity` | Exactly `ui_base`, `bootstrap_path`, `asset_fingerprint`, `ui_contract`, bound to `__HFCACHE_UI_BASE_V1__`, `__HFCACHE_UI_BOOTSTRAP_V1__`, `__HFCACHE_UI_FINGERPRINT_V1__`, `__HFCACHE_UI_CONTRACT_V1__` respectively |
| `members` | At most4096 complete records, unique and sorted by `path`; required root members `index.html`, `licenses.json`, `THIRD_PARTY_NOTICES.txt` |

Each member has exactly `path`, `bytes`, `sha256`, `mime`. Paths are canonical
relative ASCII, at most 1024 bytes/eight components/255 bytes per component, with
an alphanumeric first character and only alphanumeric, period, underscore or
hyphen thereafter. Assets other than the three required root members belong
under `assets/`. HTML is only `index.html`; plain text is only
`THIRD_PARTY_NOTICES.txt`. Extension/MIME pairs are `.html`/`text/html`,
`.css`/`text/css`, `.js`/`text/javascript`, `.json`/`application/json`,
`.png`/`image/png`, `.webp`/`image/webp`, `.woff2`/`font/woff2` and that single
`.txt`/`text/plain` exception. Reject SVG, source maps, unindexed entries,
symlinks, hardlinked members and special files. Limits are 64 MiB aggregate,
8 MiB/member and 2 MiB manifest; HTML is nonempty. The manifest's SHA-256 is its
external fingerprint, never a recursive field inside itself.

`build` contains exactly `application_version`, `source_commit` (actual 40-hex
parent), `source_snapshot_sha256`, `source_dirty` (strict boolean),
`ui_contract_version` and `rest_api_schema_version` (integer `1`),
`wire_source_digest`, `pnpm_lock_sha256`, `toolchain`, `toolchain_sha256`,
`licenses_sha256`, `notices_sha256`. All digests are lowercase SHA-256.
`toolchain` has exactly `node`, `pnpm`, `typescript`, `vite`, each nonempty
bounded printable ASCII. License and notice digests equal their member records.
Platform cryptographic libraries independently verify toolchain/captured member
bytes at build, startup and browser context boundaries; shape validation does
not pretend to establish file contents. The source inventory is computed before
bundling from actual consumed inputs; no generated self-hash is checked into
source. The installed backend's authoritative wire digest must agree before
assets are accepted. Enabled missing/mismatched assets fail startup. The separate
asset artifact does not add React, Node or frontend requirements to reader wheels.

The clean release builder also emits independent canonical `web-release.json`,
distinct from the UI manifest and rootless deployment records. It has exactly:

| Field | Contract |
| --- | --- |
| `schema_version` / `kind` | Integer `1` / `hfcache_web_release` |
| `version` | Three decimal application-version components |
| `source_commit` | Exact 40-lowercase-hex committed source identity |
| `source_files` | Canonical relative path→lowercase SHA256 map of captured committed regular source files |
| `files` | Canonical relative path→lowercase SHA256 map of UI, backend wheel/source distribution and fixed helper artifacts |
| `ui_manifest_sha256` | Exact lowercase SHA256 of `ui/manifest.json` |

The release index is at most 2 MiB. Each map has 1–8,192 entries; verification
bounds each read to 64 MiB and each map's aggregate to 256 MiB. Source/index paths
allow at most16 canonical ASCII components and1,024 characters, with an initial
period/underscore and the systemd template `@` allowed for committed source names;
`.` and `..` components
remain forbidden. UI member paths retain their stricter eight-component grammar.
The source capture
retains only the fixed repository-provided documentation alias outside the
regular-file hash map; other source symlinks refuse. The index's own SHA256 is an
explicit installer input, outside the record. It binds every indexed source and
artifact byte, matching application version, source commit, wire authority,
pnpm lock and clean UI provenance. The complete fixed helper closure must match
its indexed source originals; native shipped source trees refuse unindexed files,
directories and links. Repeated UI, wheel and sdist construction must yield
identical bytes with the existing uv backend pinned to0.11.32. The independent
[deployment golden](../tests/fixtures/schemas/deployment/web-release.json) exercises
the standard-library verifier without adding another runtime model. This is
installation/build provenance, not archive state,
a credential or installed functional acceptance. The original strict UI schema
still validates construction and API startup. Native installation selects the
captured source explicitly; the base Python-only installation remains separate.

`GET <effective-prefix>/ui/bootstrap.json` returns a plain object, outside the
REST `Envelope` and strict `/capabilities` contract:

| Field | Contract |
| --- | --- |
| `schema_version` / `kind` | Integer `2` / `hfcache_ui_bootstrap` |
| `ui_contract_version` / `rest_api_schema_version` | Integer `1`, agreeing with `build.metadata` |
| `read_profile` | Required null for legacy, or the exact seven-field indexed descriptor from `/api/v2/read-profile`; its archive UUID equals `configured_archive_id` |
| `authority` | Required exact profile/archive_id/controller_id/generation/admission projection specified below |
| `wire_source_digest` | Installed backend authority, agreeing with `build.metadata` |
| `instance_id` / `authority_epoch` | Same current 32-lowercase-hex process-lifespan identity |
| `configured_archive_id` | Canonical UUID from installed configuration, with no sentinel/health probe |
| `archive_identity_source` | `installed_policy` |
| `config_fingerprint` | Explicit `null` until an implemented authoritative configuration feature supplies a versioned contract |
| `configured_origin` | Canonical ASCII HTTPS origin, at most 4096bytes; no userinfo, path, query or fragment |
| `paths` | Required `public_prefix`, `effective_prefix`, `ui_base`, `bootstrap`, `api_base`, `mcp_base` |
| `user` | Safe exact subject/display and internal permission projection below |
| `build` | Exactly `asset_manifest_sha256` and `metadata` (the manifest's build object) |

Raw prefixes are canonical and at most 1024 UTF-8 bytes. The effective prefix equals
the public prefix, or is empty for a native Unix request. `ui_base`, `bootstrap`,
`api_base` and nonnull `mcp_base` are URI-encoded local paths to the fixed `/ui/`,
`/ui/bootstrap.json`, `/api/v1`, `/mcp/` endpoints; `mcp_base` is `null` when that
transport is unavailable. Never accept a foreign origin or infer paths from a
request header. The browser enforces 32768 bytes, depth 16, 2048 tokens and 128 keys.

Authority profile `legacy` requires null archive/controller/generation and
`admission="unavailable"`. Profile `database` requires canonical archive/controller
UUIDs, exact32-lowercase-hex generation and admission `open` or `held`; its archive
equals configured_archive_id. These are configured startup identities, not observed
health or permission to bypass current server checks. No private path, lock identity,
credential or restore artifact appears. The outer JSON schema2 is independent of
unchanged HTML/build contract1 and asset-manifest schema1. Matching wire digest
requires a compatible artifact; older strict schema1 readers refuse the new payload.

The indexed descriptor declares schema2 read support before projection readiness.
Its controller/archive/target identity is startup-pinned. Legacy command and
observer paths retain `/api/v1`; selected Library/Jobs and indexed metadata use
the same effective prefix with `/api/v2`. A visibility change that would alter strict bootstrap identity
refuses the response. [Indexed read profile](api.md#indexed-read-profile).

A matched browser serving a database-authoritative Library can also discover
read schema 3 at `/api/v3/reads/profile` using the same authenticated origin.
Its controller and original archive must agree with bootstrap. Each qualified
read carries `schema_version`, `request_id`, `observation`, `envelope`,
`next_cursor` and `publication`. The observation lists selected targets
with separate generation, coverage and freshness. An exact publication
includes its stable target, archive UUID, published subtree, paths and manifest
digest. Aggregate pages carry a null `publication` and group placements
under their repository identity. [Wire contract](api.md#target-qualified-indexed-metadata)

`user` has exactly `subject`, `display_name` (equal to stable subject),
`authentication_method`=`basic`, `credential_class`=`rest-writer`,
`rest_capabilities`=`["read","write"]`, and `admin_permissions`. The latter
contains five records sorted by capability: `config-read`, `config-write`,
`host-read`, `observer-stop`, `schedule-write`. Each has exactly `capability`,
`granted`, `effective`, `reason`; effective requires granted. The reason is
`allowed` when effective, `feature_unavailable` when granted but unavailable,
otherwise `not_granted`. An authentication grant alone does not implement a host
or configuration feature. No password/hash, bearer, Hub source, executable
request, live health claim or original operation key belongs in bootstrap.

The implemented host-status read makes `host-read` effective when its internal
capability is granted. This means the endpoint is available, without contacting
the helper at bootstrap. Its separately fetched typed status establishes current
host permissions or an explicit unavailable observation. Configuration/schedule/
observer workflows retain `feature_unavailable` until individually implemented.

Bootstrap is authenticated and `no-store`; it adds no user-management API or
receipt fields. Original operation receipts retain their strict public class
identity and handles without retrospective human attribution. See
[server serving/lifecycle](server.md), [API reference](api.md) and
[artifact/bootstrap decision](adr/decision-147.md).

### 18.4 Protected administrator record schema 1

This restart-only credential is independent of archive JSON and is never a REST,
MCP, bootstrap or operation response. [Server configuration](server.md) selects
exactly one protected file or named systemd credential. Read at most8192bytes,
pin protected descriptors and reject duplicate/unknown fields, coercion, symlinks,
unsafe ownership/modes, multiple links, races or unsupported content before any
password verification. Disabled Basic reads no record. See
[decision146](adr/decision-146.md) and [protected provisioning](web-ui/deployment.md).

| Field | Type/constraint |
| --- | --- |
| `schema_version` | Explicit integer `1`, not boolean/string |
| `subject` | Stable ASCII identifier matching `[A-Za-z0-9][A-Za-z0-9._:-]{0,127}`; retained across password rotation |
| `username` | Nonempty printable UTF-8, at most128bytes, no colon |
| `password_hash` | ASCII PHC string, exact `argon2id`, version19, ordered `m=65536,t=3,p=1`, canonical unpadded standard Base64 salt16bytes and output32bytes |

Only those four fields exist. The fixed hash profile is checked before invoking
the maintained verifier, so record parameters cannot select arbitrary resource
work. Provisioning creates a fresh random salt and exclusive mode0600 file; no
plaintext password is serialized. Its serializer follows §1's sorted keys,
two-space indentation, UTF-8 without BOM and single final newline. The independent
[protected-administrator golden](../tests/fixtures/schemas/protected-administrator.json)
freezes those bytes with an inert all-zero salt/output, not a provisioned credential.

Creation differs from archive replacement: exclusively create the new record
without following symlinks, fsync its pinned file and then its parent, and never
overwrite an existing path. A failed creation retains any created file for
inspection; it does not rename, remove or restore credential evidence. Installing
the new record and restarting a service remain separate deployment actions.
Filesystem permissions protect the hash itself
against offline guessing and replacement. The record never includes a bearer,
Hub source, Origin, operation key or host permission. A version/parameter change
needs a reviewed credential migration rather than silent coercion.

Existing operation receipts retain their exact strict class labels and schema.
Basic subject ownership changes only the private original-key digest preimage;
it adds no receipt field or historical attribution record. Keep original handles
through rotation/restart and never replay to reconstruct missing history.

### 18.5 Host status schema 1

`HostStatus` is a strict frozen public observation with required integer
`schema_version: 1`. Every field below is required, including explicit nulls;
unknown keys, bool-as-version, coercions and unsupported versions refuse. The
[golden example](../tests/fixtures/schemas/host-status.json) is illustrative data,
not an installed deployment or a permission grant.

| Field | Contract |
| --- | --- |
| `state` | `supported`, `guarded`, `unknown` or `unavailable` |
| `reason` | Null for supported/guarded; otherwise a closed safe reason from the host model |
| `profile` | `native` or `rootless` for known authority; otherwise null |
| `binding` | Known authority has exact deployment/policy SHA256, bounded release version, source commit/snapshot/dirty, configured archive UUID and literal `/srv/hfcache`; otherwise null |
| `permissions` | Exactly six strict booleans: archive, hub, control, schedule, configuration, observer |
| `permission_reasons` | The same six keys, each `granted`, `policy-denied`, `guard-held`, `profile-unproved`, `authority-unknown` or `helper-unavailable` |
| `facts` | Known authority has guard, archive_mount, units and sync_schedule; otherwise null |

A true permission requires exactly `granted`; unknown/unavailable cannot contain
any true permission or partial binding/facts. Rootless schedule and observer are
always false. `guarded` is equivalent to a held original guard, which also denies
archive actions. `absent` and `inactive` are distinct known guard observations.
Archive mount is `nfs-ro`, `nfs-rw`, `local-ro`, `local-rw` or `absent`; local
fixture evidence never proves live NAS acceptance.

`units` contains exactly `hfcache-sync.service`, `hfcache-verify.service`,
`hfcache-sync.timer`, `hfcache-verify.timer`. Each has required closed `load`,
`active`, `unit_file` values. These are observations, never generic unit selectors.
`sync_schedule` has exactly `state`, `reason`, `revision`, `source`, `on_calendar`,
`randomized_delay_sec`. An `observed` schedule requires null reason, opaque HMAC
SHA256 revision, source `default` or `managed`, and nonempty printable-ASCII
calendar of at most4096 characters; optional delay is printable ASCII of
length1..256. `unavailable` requires `profile-unproved` or `facts-unavailable` and
null revision/source/calendar/delay. Verification scheduling remains display-only.

The normal read wrapper binds the configured archive UUID and command `host status`.
Permission/status observation grants no future action lease, validates no new
calendar, and changes neither archive nor durable operation formats. Independent
private policy/deployment/address records are specified in
[protected host administration](host-administration.md).

The new protected deployment index additionally requires
`selinux_installation_sha256` and the fixed `helper_selinux_policy` source
binding. Its independently installed SELinux receipt has exactly
`schema_version`, `module`, `domain`, `kernel_policy_sha256` and `labels`.
The module identifies the reviewed source and loaded module at provisioning;
the fifteen base label roles contain fixed type names and no caller-selected paths.
Explicit integer version1 preserves existing read/configuration provisioning.
Explicit integer version2 additionally requires all four fixed roles
`schedule_directory`, `schedule_file`, `host_action_state` and `sync_timer_unit`,
with the exact types in the [label contract](host-administration.md#mandatory-selinux-isolation).
Version2 may additionally contain only `observer_state`, exactly
`hfcache_sync_observer_state_t`, for independently provisioned native observer
control. Without it, a schedule-only version2 profile remains valid. The
top-level fields and module version1 remain unchanged. No missing base/host group,
other extra or caller-selected role is accepted for either version. Version1 cannot
claim the additional native host effects; version2 itself grants no permission.
Native deployment bindings additionally permit only the optional
`sync_observer_context` role for the exact fixed packaged/system context fragment.
Its digest joins the selected authority table. Existing native indexes without it
retain independent reads/configuration/schedule; rootless cannot contain it.
`engine_locks` has the one fixed type `hfcache_host_helper_engine_lock_t` for
exactly the two existing rootless64B persistent image/layer locks, the fixed
zero-byte stock runtime alive lock and the fixed64B runtime
`/run/user/<protected host UID>/containers/overlay-layers/mountpoints.lock`.
These four ordinary leaves share that role; no additional receipt role or
caller-selected path is introduced.
Runtime checks
use fixed paths and no-follow inode/label metadata; the receipt adds no path
selector or historical inode identity. Current inspection brackets inode/ancestor
identity; it detects no prior otherwise-valid same-type replacement. Absent or
wrong/default-type-recreated locks require independent root provisioning,
including runtime lock recreation after reboot. The role is not a database
`LibpodTmp` attestation; independent default-runtime/configuration/database-epoch
proof and engine-account trust remain required. This role imposes no Podman or
lock-path prerequisite on native-only use.
The separate `engine_shared_memory` role requires only
`hfcache_host_helper_engine_shm_t` for the one existing fixed UID-derived stock
shared-memory segment. It accepts no path/size/lock-count selector or historical
inode identity. Rootless metadata checks require ordinary single-link0600/82488B
account-owned stock state and exact root:root01777 sticky `/dev/shm`; no other
writable ancestry is accepted. Within each capture full metadata rejoins;
command comparison excludes coordination timestamp changes while binding stable
inode/label/principal/mode/link/size/ancestor identity. This attests no shared
contents integrity. Recreation/reboot requires independent root provisioning;
native-only use has no corresponding engine prerequisite.
`application_config` covers shared application-readable configuration leaves,
including helper-owned candidate/backup and retained original predecessor/backup
inodes; only the fixed guarded helper may write them. `configuration_directory`,
`application_state` and `configuration_guard` bind the distinct directory, private
state and lock/pending types. `configuration` retains the separate private helper
authority type. The fixed
`hub_home` and `hub_cache` roles cover writable Hub state, including the mounted
`/var/cache/hfcache` parent and its descendants, with a distinct type that the
helper cannot read. Immutable credential roles retain their separate type.
The authenticated opt-in container path preserves these labels instead of
recursively relabeling the two Hub mounts; root provisioning must prove actual
existing and newly created leaf labels.
The kernel digest and hidden-object labels attest root provisioning. Runtime
checks separately require Enforcing, the exact helper domain and the visible
fixed labels; they do not pretend to rehash the kernel policy or inspect through
masked paths. See the [mandatory SELinux contract](host-administration.md#mandatory-selinux-isolation)
for exact constants, bounds and required installed evidence. These are new
helper-only records, with no change to existing archive/operation formats or
public REST/MCP credential schemas.

<a id="185-managed-configuration-projections-schema-1"></a>

### 18.6 Managed configuration projections schema 1

These public DTOs are independent of legacy literal/installed validation and plan
payloads. Every field is required, versions are integer1, unknown/coercive fields
refuse, and identities use existing archive/selector grammars.

| Projection | Required fields |
| --- | --- |
| Configuration read | `schema_version`, `archive_id`, opaque `base_revision`, `editable`, `editable_fields`, `protected_fields` |
| Managed validation | `schema_version`, `archive_id`, opaque `base_revision`, opaque `candidate_revision`, exact `required_selectors`, `valid=true` |
| Managed assessment | `schema_version`, `archive_id`, opaque `base_revision`, opaque `candidate_revision`, exact `required_selectors`, `complete`, nullable `sizing` |

Editable configuration has eleven settings under the existing storage/sync/
verification/repair tables plus complete repository configurations; protected
fields never appear as replacement placeholders. Fixed field metadata has safe
names/descriptions only. Empty scope requires null sizing. Nonempty complete
assessment requires exactly all derived enabled repositories, available upstream
state, resolved immutable SHAs and all numeric sizing facts. Partial/refused sizing
cannot be a complete preview. Public projections contain no candidate text or
secret-dependent full-document hash. See [managed API](api.md#managed-configuration-read-and-assessment-responses).

<a id="186-browser-recovery-metadata-schema-1"></a>

### 18.7 Browser recovery metadata schema 1

This independent browser-local storage format is not an archive record, API receipt or
execution ledger. Its fixed storage key is `hfcache.web.operations.v1`; the exact
top-level object is `{schemaVersion:1,records:[...]}`. Closed decoding rejects
unknown/coercive fields, malformed identities and unsupported versions before
use. At most32 records and64KiB of encoded metadata are retained, including a
1024-byte growth reserve per unresolved record. Unresolved entries are never
evicted to make room.

Each record has exactly these fields:

| Fields | Meaning |
| --- | --- |
| `schemaVersion`, `recordId` | Integer1 and the browser-local record identity; this is not a server operation ID. |
| `handles` | Either `kind:"basic-key"` with `key` and nullable `operationId`, or `kind:"imported"` with nullable `operationId` and nullable `legacyKey:{value,credentialClass}`. |
| `originalAuthority` | A tagged `web` scope, retained historical interface authority, or `unknown`; original authority is separate from the current observer. |
| `observationTarget` | The validated current target scope. It cannot silently rewrite original authority. |
| `source`, `action`, `route` | Source identifies the web UI, a retained historical interface or manual import; nullable action/route use the closed supported-action mapping. Imported unknown actions are not submission authority. |
| `receiptIdentity` | Null or the exact safe original receipt fields: `operation_id`, `principal`, `route`, `archive_id`, `config_fingerprint`, `created_at`. |
| `createdAt`, `updatedAt` | Bounded browser metadata timestamps, not server execution evidence. |
| `state`, `terminal` | A local recovery classification and nullable safe terminal summary. Saved summaries remain unverified after restore. |

Scope fields are `origin`, `publicPrefix`, `authorityEpoch`, `subject`,
`credentialClass`, nullable `instanceId`, nullable `archiveId` and nullable
`configFingerprint`. Historical interface authority retains its `host`, `profile`,
`endpoint`, `credentialClass`, nullable `archiveId` and `authorityFingerprint`.
Retained historical tags remain schema1 compatibility aliases under the closed
[recovery decoder](../web/src/state/operation-registry.ts); removal of the earlier
interface does not rewrite saved records or grant them current submission
authority. Local authentication generation is an in-memory invalidation boundary,
never a persisted proof that saved evidence is current.

Recovery states are `prepared`, `uncertain`, `accepted`, `observing`, `missing`,
`unavailable`, `conflict`, `unverified`, `terminal` and `reference`. The terminal
summary contains only `command`, `exitCode`, `outcome`, `runId` and nullable
`code`; it contains no Envelope/body. Public credential class never establishes
the imported operation's creator or key ownership. Legacy bearer keys and
Basic-subject keys remain distinct namespaces.

There is no persisted `not_submitted` state or flag. A proven current-session
pre-fetch refusal can remove only its own fresh prepared record, with durable
removal before unblocking; a local not-submitted summary remains memory-only.
Failed removal persistence retains the key and block. Missing/expired receipts
never trigger automatic record cleanup. Passwords, tokens, request/result bodies,
configuration drafts and raw logs are forbidden. See [browser recovery](web-ui/operations.md).


<a id="browser-recovery-metadata-schema-2"></a>

#### 18.7.1 Browser recovery metadata schema 2

The accepted [reconciliation protocol](job-recovery.md#browser-reconciliation-and-compatibility)
migrates the same `hfcache.web.operations.v1` storage key atomically to top-level
and record `schemaVersion:2`. Preserve all schema-1 fields and values except the
explicit format versions, add required nullable `disposition` and extend local
state with `not_admitted` and `retired_unknown`. Disposition is the exact safe
public projection from §13.3; it contains no raw digest/key or private review.
Existing handles remain untouched. Restored records, including closed ones,
require fresh GET verification; persisted state never supplies fresh proof.
The 32-record/64KiB/growth-reserve limits remain. Precompute/validate the entire
migration before one atomic storage replacement; inability to replace preserves
old stored bytes and blocks submission. After replacement, unverifiable readback
retains the exact original in validated memory/export and blocks submission;
concurrent or unknown current bytes must never be blindly overwritten. Schema-1 readers must reject schema 2 without rewriting it.
The schema2 golden fixture is
[the browser recovery fixture](../web/test/fixtures/operation-registry-v2.json).
A not-admitted disposition is saved causally only for the new closed response
and its authenticated own-key GET; restore requires fresh identical public
projection/ID verification. Older unresolved schema1 records gain no such proof
from migration or a later refusal. Both formats remain exportable; cross-tab
edits invalidate current proof. No
saved bodies, drafts, credentials, replay or automatic retirement is added.

Reviewed retirement may preserve an original browser operation ID, receipt
identity and saved terminal summary when the current own-key intent is unknown.
These retained fields remain historical evidence; they are never overwritten by
closure or promoted to fresh outcome proof. A retained-ID Review action requires
fresh RAM-only own-key unknown evidence under the current authentication and
visibility context. Conflict remains blocked for operator review; a not-admitted
projection cannot contradict retained admission. Record-specific observation
authorizations bind the current disposition, and closure fences older callbacks
without clearing independent configuration or host-effect precautions.

<a id="187-fixed-host-action-projections-schema-1"></a>

### 18.8 Fixed host-action projections schema 1


`SchemaOne`: exact integer1 (not bool). `Id`: lowercase32hex. `Digest/Revision`:
lowercase64hex. `Calendar`: printableASCII1..4096, nonwhitespace, no backslash.
`Delay`: printableASCII1..256, nonwhitespace, no backslash; optional is null,
not empty string. Values are passed after fixed argv `--`, never shell text.
`OutcomeState`: prepared | unchanged | effect_unconfirmed | confirmed | conflict |
unknown. Only confirmed/unchanged AND pending=false can settle effect certainty.
Confirmed+pending=true MUST remain valid for crash after durable outcome and
before marker removal. Outcome read never removes that marker.

#### Exact request/validation models

- `ScheduleValidationRequest {on_calendar:Calendar, randomized_delay_sec:Delay|null}`
- `ScheduleValidation {schema_version:1, archive_id:ArchiveId,
  on_calendar:Calendar, randomized_delay_sec:Delay|null,
  normalized_on_calendar:Calendar, normalized_randomized_delay_sec:Delay|null,
  next_elapse:string|null}`. `next_elapse` max512 printableASCII is the bounded
  actual tool description, not an invented UTC instant or execution promise.
  Normalized delay null exactly when request delay null; echo fields must match
  original request in typed client. No expected revision or receipt is needed.
- `ScheduleChangeRequest`: strict discriminated union:
  `{action:pause|resume|reset, expected_revision:Revision}` OR
  `{action:replace, expected_revision:Revision, on_calendar:Calendar,
    randomized_delay_sec:Delay|null}`. No other variant accepts calendar/delay.
- `ObserverExpected {boot_id:canonical UUID, invocation_id:Id,
  main_pid:integer 2..2147483647, start_ticks:integer 1..9007199254740991}`.
- `ObserverStopRequest {expected:ObserverExpected}`. No unit/path/manager/UID
  field is accepted. Fixed unit is derived server-side.

#### Read-only observer status

`HostObserverStatus {schema_version:1, archive_id:ArchiveId,
 profile:native|rootless|null, host_binding:HostBinding|null,
 permissions:{schedule:bool,observer:bool},
 permission_reasons:{schedule:HostPermissionReason,observer:HostPermissionReason},
 state:observed|inactive|unavailable,
 reason:HostReason|profile-unproved|null,
 unit:literal hfcache-sync.service, expected:ObserverExpected|null}`.

This is the dedicated host-action authority projection. It reuses the exact
existing HostBinding (deployment/policy/release/source/archive) and the closed
HostPermissionReason values for the TWO effective flags only. Every true flag
must have reason granted; unknown authority has both false and no expected tuple.
Known rootless can retain profile+host_binding while unavailable/profile-unproved,
both permissions false and reasons profile-unproved. Observed requires native+
known host_binding+expected+reasonnull; inactive requires native+known host_binding
+expectednull+reasonnull. Binding.archive_id must equal outer archive_id.
Unavailable unknown helper may have profilenull/host_bindingnull and never grants.

Internal fixed inspection may validate finite activating/deactivating service
facts to authenticate an actual oneshot invocation. Do not widen old public
HostStatus1 or normalize activating to active: its old projection safely remains
facts-unavailable. New fixed host-action authorization uses THIS status and fresh
expected invocation, not a permissive oldstatus fallback. No field claims API
operation completion. HOST_READ gates reads; schedule/observer grants remain
independently protected, freshly checked on effect. No unit/path/manager is
accepted as a caller-selected command.

A native observed tuple or genuinely inactive state can have schedule granted
and observer denied/profile-unproved when optional confined observer provisioning
is absent. Identity observation does not grant signaling authority. Do not replace
a known running observer with an inactive claim or make schedule authority depend
on this optional observer provisioning. Exact manager/process SIDs remain private
authority checks; they add no caller-controlled field to ObserverExpected.

#### Keyed outcome projections

Common required fields on each distinct model:
`schema_version:1, archive_id:ArchiveId, operation_id:Id,
 request_digest:Digest, state:OutcomeState, pending:bool`.

`ScheduleChangeOutcome` adds exactly:
- `action:pause|resume|replace|reset|null`
- `expected_revision:Revision|null`
- `stored_revision:Revision|null`
- `file_state:unchanged|installed|removed|unknown`
- `manager_state:not_sent|reload_acknowledged|timer_acknowledged|unknown`
- `timer_was_active:bool|null`
- `timer_is_active:bool|null`

This separates stored bytes from ordered manager acknowledgement. No raw drop-in,
calendar, exception or secret enters the receipt/outcome. Missing history uses
unknown with nullable action/revisions/timer observations and unknown effects;
known captured fields may survive unknown if coherent. Every nonunknown state
requires action+both revisions; confirmed requires known timer before/after and
known file/manager observations. Prepared is pending, unchanged-file/not_sent, with matching expected/stored
revision. Unchanged means a durably proved pre-effect refusal with no manager
action and pending=false. Its stored revision may differ from expected only
with unchanged file, not_sent manager and known equal before/after timer state;
never serialize the stale expected revision as the actual stored one. Conflict remains
unknown-effects to clients even if marker absent. Confirmed pause/resume must
have unchanged file/revision, timer_acknowledged and false/true final timer
respectively. Confirmed replace/reset must have reload_acknowledged when the
prior timer was inactive (still inactive), or timer_acknowledged after reload
when it was active (still active). Reset allows removed or unchanged when no
managed file existed; replace installed. No enablement action is modeled.

`ObserverStopOutcome` adds exactly:
- `expected:ObserverExpected|null`
- `stop_state:not_sent|acknowledged|exit_confirmed|unknown`

Every nonunknown state requires expected. Confirmed requires exit_confirmed for
that ORIGINAL binding; acknowledged alone is effect_unconfirmed. Unchanged
requires not_sent. Current or replacement invocation is not substituted into
expected; obtain a new status read separately. A confirmed+pendingtrue crash is
still blocked by controller. No success claim about accepted API/domain work.

Private effect frames include operation_id+request_digest and the exact typed
request. Private outcome reads take only operation_id+request_digest. Public GET
routes use original Basic subject/key lookup plus exact route/ID, then stored
request_digest; no fresh write grant, new key, replay or generic manager action.
Fixed original-outcome reads:
GET /host/sync-schedule/changes/{operation_id}
GET /host/sync-observer/stops/{operation_id}
The two mutation routes use existing AcceptanceResponse/operation GET/events/
result unchanged, with new exact payload authorities/command bindings.

#### Bounded journal

`JournalSource`: sync-observer | verify-observer, fixed to system sync/verify
service only. No API/worker/helper or caller-selected sources are accepted.
`JournalQuery {source:JournalSource, cursor:string|null, limit:integer1..80}`;
omitted cursor means null, omitted limit means80. Cursor max2048 printableASCII,
opaque and authenticated to source/boot/authority; never a raw filter or argv.

`HostJournalPage {schema_version:1, archive_id:ArchiveId, source:JournalSource,
 entries:list[HostJournalEntry] max80, next_cursor:string|null max2048,
 gap:bool, truncated:bool}`.
`HostJournalEntry {at:UTC timestamp|null, message:string}` with actual timestamp
when supplied, UTF8 message<=8192 bytes, aggregate messageUTF8<=65536 bytes.
Whole encoded page<=512KiB, helper raw/process/time budgets separately fixed.
At most requested limit entries; request source must equal response source.
Malformed/forged/source-mismatched cursor refuses; an authenticated cursor whose
boot/history vanished yields explicit gap (never completion). Truncated reflects
line/aggregate/display omission; gap also covers lost history. Messages contain only the closed event/level/run-ID projection specified in
[host administration](host-administration.md#fixed-schedule-observer-and-journal-operations),
and are rendered as plain text. No operation IDs/results
are inferred from logs, no unbounded follower or additional framework.


Private effect bodies are exactly `{operation_id,request_digest,request}` where
request is the corresponding strict schedule-change or observer-stop request.
Private outcome reads accept exactly `{operation_id,request_digest}`.
`observer-status` has an empty body; `schedule-validate` is the exact validation
request; `journal-read` has all three resolved query fields. Private history uses
its own authenticated schema/domain and original-ID binding; it does not change
archive, API-receipt, configuration or browser persisted schemas. Native host
labels are optional protected provisioning for the new capabilities; old read/
configuration-only evidence remains valid without new grants. See
[decision156](adr/decision-156.md).

<a id="protected-writer-runtime-schema-2"></a>

### 18.9 Protected writer runtime schema 2

The accepted [writer decision](adr/decision-165.md) requires independent runtime
schema 2 with required `schema_version`, `service_uid`, `service_gid`, `app_image`,
`caddy_image` and `archive_mode`. Manual writer releases with a captured enabled
host helper may also carry `provider_api_projection = true`. With that projection
a separately indexed `provider_owner_registration = true` enrolls the selected
API to offer its original startup and SQL locks. Both options accept only the
literal boolean true when present. An enrolled release may also choose
`provider_custody_profile` with the literal `isolated-registration-v1` or
`stock-registration-v1`. The stock profile requires the separately enrolled
system services and the selected, paused database API.

The enrolled helper startup binding uses integer schema version 2 and adds
one field to version 1. Its `provider_owner_registration` object contains the canonical
`archive_id` UUID and the 64-character lowercase `runtime_profile_sha256` from
the independently verified deployment index. The armed stock helper uses
schema version 3, adding `stock_marker_sha256` to the version 2 fields.
This lowercase SHA-256 binds the original parent directory's device, inode
and mode, the selected marker's device, inode, mode, link count, size and
nanosecond modification and change times, and the SHA-256 of its bytes.
It lets the keep-id API check the same publication seen by the host helper.
Earlier unenrolled releases retain their version 1 binding. See
[stock enrollment](stock-rootless-registration.md) and the
[registration lifecycle](storage-provider.md#keep-blocked-work-owned).

Existing field constraints remain; mode is
exactly `guarded-readonly` or `manual-writer`. Existing runtime schema 1 remains
readable only as guarded-readonly. The matching container-release manifest
schema 2 retains every existing field and adds required `archive_mode` and
`release_id`, the latter exactly `<version>-<archive_mode>` with no arbitrary
suffix. Physical release directory/current selector/helper selector_target use
release_id; package/UI version remains the original semver. Schema-1 version-only
release identities remain supported. Both mode siblings are immutable and share
source/image/UI while binding their own rendered runtime bytes. The artifact
index schema 1 remains unchanged and covers exact new rendered bytes. The
independent helper index binds `profile_evidence.archive_mode` to the same closed
value; omission is guarded-readonly only. Prior strict runtime/manifest/helper
readers must refuse writer state. No upgrade of archive, receipt or SELinux
installation-receipt formats follows. The helper `release` object retains
`version` and `selector_target`, adding `release_id` for schema-2 siblings; that
ID must be exactly version plus the independently bound evidence mode. A legacy
release without the ID accepts only guarded-readonly evidence. Strict predecessor
readers refuse the extended objects. The implementation supplies executable source and
[manifest2](../tests/fixtures/schemas/deployment/container-release2.json) /
[runtime2](../tests/fixtures/schemas/deployment/rootless-runtime2.json) goldens;
exact 0.3.1 parser refusals are owned source evidence with modeled protected
metadata; actual installed rollback evidence remains separately scoped.


## 19. Local read index

The SQLite index is private, derived state. It is not a portable archive format,
consumer manifest or operation store. See [operator setup and recovery](database-operations.md)
for its supported location and ownership. SQLite application ID `0x48464352`,
`user_version` and the ordered migration-checksum ledger distinguish it from other
local files. Unknown identities or migration versions refuse; migrations never
rewrite archive metadata.

| Record family | Identity and meaning |
| --- | --- |
| Target | Named local projection scope bound to the configured archive UUID. The legacy projection sets its enabled flag only for `default`. The [storage target registry](#storage-target-compatibility-boundary) owns each target's desired lifecycle. A row records identity without proving a mount. |
| Repository and upstream | `(type, ID)` preserves model/dataset collisions. Upstream endpoint is a separate key; a configuration endpoint change cannot rewrite historical manifest provenance. |
| Catalog generation | One target, imported policy and curation identities, domain observation times and declared coverage. Staging or failed generations cannot be selected. |
| Placement, intent and tags | One repository in one target/catalog generation. Configured, disabled, archived, unpublished and unknown retain distinct meaning. Configured empty tags and unknown tags differ. |
| Immutable publication evidence | Target, repository, full SHA and publication ID, with original manifest digest, locator and header. A repair may share the predecessor's SHA and publication generation. |
| Retained and current membership | Bound to that exact evidence and catalog generation. Only one retained instance per SHA and one current instance per repository; explicit current reference selects it and retains its own observed timestamp. |
| Files and dependencies | Separate exact-publication rows. Files follow binary path order; dependencies preserve original ordinal, including equal sort keys. |
| Technical observation | Exact generation/publication/manifest digest, extractor and observation time. `missing`, `usable`, `partial`, `unsupported` and `failed` remain distinguishable. |
| Variants and dataset formats | Exact publication and observation generation. One eligible model variant supplies all technical predicates. Dataset formats do not create model variants. |
| Cards and verification | Evidence keyed by exact publication and source digest, separately linked from a catalog generation. Ingestion hashing does not establish verification confidence. |
| Reports | Target and original run ID, canonical source filename, original header, source digest and ordinal collection rows. Generation membership controls visibility. Ordering follows the reverse filename, even for reports in the same second. |
| Health | Separate target observation generation and timestamp. A health update does not select a catalog or invalidate a catalog cursor. |
| Collector progress | Separate heartbeat generation, phase, pending domains, scoped count, local writer queue depth, attempt time and last complete scan. The in-memory hints are advisory. |
| Storage observations | Separate capacity and estimate attempts and last successful payloads. A success retains its observed time and catalog generation. A failed attempt preserves that payload with its older provenance. |

Scope-qualified foreign keys prevent a placement or observation from borrowing
another target's publication. Generation cleanup may remove derived membership,
tags and supplemental projections; it does not cascade to immutable manifest,
card, verification or report evidence and has no filesystem mutation authority.
Immutable evidence refuses in-place updates. The selected generation cannot be
removed, demoted or moved backward. Reconciliation must validate
evidence and coverage before selecting a replacement in one transaction.
Private import checkpoints keep the normalized source fingerprint and optional
domain coverage. A failed optional domain can carry forward an earlier
observation for the same immutable identity with its original time and digest.
Per-record failure markers distinguish carried evidence from an observed missing
source. An exact repair predecessor may be present without retained or current
membership while its committed retirement record and original instance validate.

Unbounded manifest byte counts and publication generation ordinals use canonical
nonnegative decimal text in SQL, with integer reconstruction in Python. Sort
unbounded numbers by length then binary text; never extract large integers through
SQLite floating-point JSON numeric conversion. Variant bytes fit the existing
signed-64-bit domain. Headers and normalized JSON entries preserve exact integer
values without rounding. Public browser transport retains its explicit exact
integer limit and refuses unsafe numeric input rather than approximating it.
Digests of source files identify their original validated bytes, not a digest of
reserialized headers. Indexed import refuses ambiguous keys, invalid Unicode
strings and nonfinite numbers before splitting evidence. Private evidence
fingerprints do not become public cursors.

Indexed responses use exact JSON integer values. Capacity and verification
observations are tied to their observation times and catalog generation. File
and dependency pages are projections of the original manifest. A page preserves
the manifest digest and collection order, including exact byte counts. Consumers
verify the complete durable manifest from its canonical source when using bytes.

## Database-owned command contract

The [durable job contract](jobs.md) defines the separate `jobs-v1` admission
namespace and typed immutable intent. `job_contract.py` provides pure lifecycle
and intent validators; it does not install a SQL schema or select authority.
Append migrations without editing accepted checksums or repurposing
generation-scoped `configured_intent`. The legacy
receipt/result/intent schemas remain unchanged and non-executable on import.

### Product configuration schema and interchange

The fifth SQLite migration appends product configuration without changing any of
the four accepted read-projection migration checksums. `configuration_owner` binds
protected bootstrap identity and the current immutable policy version. Library
heads reference immutable versions; tags and ordered dependencies reference exact
entry versions. Audits retain actor identity, action, time and old/new versions.
Removal appends a tombstone; it does not delete publication evidence, historical
intent or version identity. SQL constraints reject history rewrites and head
regression. Deployment authority selection remains a separate unimplemented step.

Schema-1 LibraryInterchange contains only `policy` and unique `repositories` in
addition to its version. Its deterministic golden fixture is
[library-interchange.json](../tests/fixtures/schemas/library-interchange.json),
constructed by the shared fixture builder. It excludes bootstrap/credentials,
accepted jobs and authority metadata and is not a database backup. Current
resource requests/views are strict independent DTOs, specified by the
[API contract](api.md#sql-library-resource-requests).

### Durable admission schema

Migration6 appends jobs, immutable specifications, normalized items, permanent
principal/key bindings, events, results and non-executable legacy fences. It retains
all five prior checksums. A reciprocal deferred admission seal makes native COMMIT
fail unless the job has its validated specification, complete item set, binding
and matching first event. The persistent seal survives verbose-history retention.

Job identity includes its original principal, command, intent digest, policy/target
binding, creation time and capacity reservation. State/version transitions are
monotone, terminal outcomes immutable and resolved item SHAs once-set. Replacement
inserts cannot bypass immutability through SQLite's REPLACE behavior. Library heads
publish only after their version children; later inserts and replacement of sealed
configuration/audit evidence refuse. No accepted historical migration is rewritten.

Schema1/jobs-v1 specifications retain selected Library versions and nonsecret
policy, request identity, default archive/authority and managed dependency IDs.
The strict JSON decoder accepts only the closed command model. Current adapters
support Sync, saved-intent Plan and a separate revision-verification intent; the SQL command vocabulary does not itself
grant execution authority. New request digests, specification digests and key
digests have separate domains. Basic subjects and bearer classes remain distinct.

[library-job-intent.json](../tests/fixtures/schemas/library-job-intent.json) and
[job-admission-event.json](../tests/fixtures/schemas/job-admission-event.json) are
the deterministic golden shapes. SQL JSON fields use their JSON-mode decoder,
including exact closed StrEnums; archive-file parsing remains unchanged.
The controller verifies specification/result content digests and exact domain
identity. SQL digest syntax or a progress event alone cannot prove an outcome.

Verbose retention validates known terminal specifications, events and result bytes
before a guarded deletion. Unknown/future/corrupt evidence is preserved. Compact
terminal summaries, job/spec/item identities and principal bindings remain; no
missing historical key becomes an implicit new admission. Database snapshots,
restore fencing and authority selection remain separate required operations.

### Claimed attempt schema

Migration7 appends physical process incarnations, permanent logical execution
epochs, paused execution control, attempts and deferred claim seals. Native
uniqueness retains one active workflow while claimed, running, stopping or
uncertain; heartbeat expiry changes no ownership. Immutable message identities,
payload digests and acknowledgements reject changed duplicates and stale scope.
Stop evidence, phase/publication checkpoints, actual transaction IDs and original
attempt results remain separate from final job results. The first six migration
checksums and all admitted intent remain unchanged.

A controller restart can change its physical incarnation while reconnecting the
same logical execution/attempt. Restore requires a new logical execution identity
and a separately tested paused reconciliation barrier. Raw attempt capabilities
and worker/Hub/public credentials never become SQL command data. Only capability
digests are retained. Current-Library label snapshots are bounded, complete
observations; they cannot replace frozen execution configuration or provenance.

Revision-verification intent has an explicit immutable selector and empty transfer
items, rather than invented Library entries. The operational configuration
fingerprint remains the canonical actual frozen configuration; resource versions
and the full managed-ID warning set remain in the separate job intent digest.

Golden shapes are [verification intent](../tests/fixtures/schemas/verification-job-intent.json),
[attempt event](../tests/fixtures/schemas/job-attempt-event.json),
[phase event](../tests/fixtures/schemas/job-phase-event.json),
[outcome event](../tests/fixtures/schemas/job-outcome-event.json) and
[attention event](../tests/fixtures/schemas/job-attention-event.json).
The [report ACK](../tests/fixtures/schemas/job-report-ack.json) and
[Library metadata snapshot](../tests/fixtures/schemas/library-metadata-snapshot.json)
are private protocol/storage examples, not browser or public transport authority.
Every metadata snapshot explicitly requires schema1; missing or coerced versions
refuse. Complete metadata is bounded to10,000 entries/8MiB.

Original canonical attempt Envelopes are bounded to4MiB. A report's fixed
kind/envelope wrapper adds at most64 bytes; it does not increase the original
result allowance. Final item facts use a separate compact versioned classification
and digest of the validated repository result. They neither truncate nor replace
the full original result, including long errors and warnings.

### Scoped resource accounting

Schema 21 retains one `job_capacity_allocations` row per physical v4 attempt
and one `job_capacity_controls` marker per newly sealed control-only v3
attempt.
The grant's primary key identifies the exact attempt, epoch, execution,
controller, worker and frozen storage scope. The allocation records its
revision, remaining bytes, reserved transfer/hash slots, admission limits,
live free-space observation and safety floor. `capacity_clock` orders live
samples and changes to physical obligations. The scheduler keeps bounded
per-job visit and queue information. All these tables belong to the selected
writer and the whole-image backup. Reservation values use nonnegative SQLite
integers. Job metadata limits charge the finite SQL rows independently of the
physical space they describe.

The original physical proposal is canonical UTF-8 JSON, at most 4 KiB.
Its SHA-256 covers the exact stored bytes. It carries the plan digest and
commit, the Sync transaction or Verify publication and manifest, the
captured root device and inode, geometry, sizing and requested slots.
The proposal survives every later sample or resize. Frozen storage scope
supplies target identity and quota domain. A missing domain and the
protected names `unknown` and `original-unknown` require exclusive use
across every potentially shared domain.

Parent and child phase pins retain separate immutable challenges. Each
standalone child records the exact parent and child boot, UID, PID, start
ticks, session and process group. A Sync joins its transfer child before
arming its hash child under the original parent pin. Verify has one child.
A joined preparation stores one bounded canonical receipt and its digest.
It compares the exact original child joins and retains the allocation.
The protected retirement ties every parent pin and child challenge to the
original stopped effect proof and frozen target reconciliation. The whole
image preserves these records with scheduler cursors and queue reasons.

Schema 22 extends the closed capacity proposal for an enrolled transfer
with `publication_enrollment`, a 64-character lowercase hexadecimal SHA-256.
The field is absent on preparation-only transfers and Verify proposals.
Explicit null, duplicate, unknown or missing keys refuse admission. The
issuer hashes the complete canonical proposal, including the enrollment
when present. Existing schema 21 proposal bytes retain their original
digests. See [scoped capacity and scheduling](database-authority.md#scoped-capacity-and-scheduling).

### Measured progress and event retention

Migration 8 appends current measurement rows and permanent event-retention floors.
The first seven migration checksums and every original frozen specification stay
unchanged. The current rows bind their original attempt, item/metric scope and
immutable accepted message. They do not grant execution, publication or retry
authority. Counters are SQLite TEXT containing canonical unsigned64 decimal
values from 0 through 18446744073709551615; they never pass through SQL REAL or a
JavaScript Number. Updates cannot decrease a counter or change a known total.

Schema 1 `JobMeasurement` contains `item_ordinal`, `metric`, `value` and `total`.
The ordinal is null for revision verification. The two metrics are
`transferred_bytes` and `verification_read_bytes`. Values/totals are decimal
strings; unknown totals are explicit null. Only a complete content-read scope
has a known total, exactly equal to its measured value. Ordered batches contain
at most 200 unique item/metric identities. A progress event adds its attempt ID
and epoch to that batch. Original numeric run-report estimates keep their
separate established meaning.

`JobProgressSnapshot` includes explicit schema 1, archive/logical execution
identity, observation time, authoritative header/items, nullable latest attempt,
measurements and `pruned_through`. `JobEventPage` includes explicit schema 1,
job/execution identity, requested `after`, retention floor, latest sequence,
history-expiry flag, contiguous events, nullable `next_after` and nullable
`resync`. The three resync reasons are `epoch_changed`, `retention_gap` and
`history_expired`. A resync page contains no events or continuation. A normal
page never silently skips a sequence. All public sequences remain bounded to
JavaScript's safe integer range; only the byte counters use decimal text.

Prefix retention validates the complete eligible evidence before advancing its
floor and deleting a prefix in the same transaction. Admission/specification,
principal bindings, attempt/checkpoint facts and compact terminal summaries
survive. Unknown or corrupt evidence refuses retention rather than disappearing.
Verbose-history expiration is distinct from ordinary event-prefix pruning.
Expired original result bytes return HFAPI025, without changing the compact
known outcome or granting permission to execute again.

Verbose expiration validates all eligible batch members before one guarded
transaction. Its legacy compatibility path retains the original known-Envelope
byte count/digest/run/exit checks for historical jobs without attempts, and allows
valid cancellation before execution with no result. It never promotes those
records into current execution proof. The public original-result route still
requires the sealed attempt and exact original outcome evidence.

The private WorkerHello and WorkerClaim explicitly require `progress_version=1`
before any new dispatch. Original schema 1 report/ACK formats remain readable for
already observed immutable messages; fresh incompatible peers refuse before
execution. The [event reference](jobs.md#advanced-event-observation) defines
finite stream frames, scoped IDs and connection/retention budgets.

Golden shapes are the [progress event](../tests/fixtures/schemas/job-progress-event.json),
[current snapshot](../tests/fixtures/schemas/job-progress-snapshot.json),
[event page](../tests/fixtures/schemas/job-event-page.json) and
[stream end](../tests/fixtures/schemas/job-stream-end.json).
They are public observation shapes; none is an archive manifest, execution plan
or authority to replay a job. Existing intent, report and ACK golden bytes remain
unchanged.

### Recovery, actions and desired schedules

Migration9 appends immutable action bindings, explicit retry sources/item mapping,
attempt work, joined-operation stop proof, recovery/item/aggregate evidence and
safe stopped-cancellation completion. It preserves the first eight checksums.
Each attempt's version1 `FrozenAttemptWork` has a command and nullable
`selected_ordinals`: Sync requires a nonempty sorted unique subset; Plan/Verify
require null. Empty never means all. The operational fingerprint remains that of
the full admitted configuration. Retry children have separate immutable native
lineage and initially seeded historical pins; existing canonical intent grammar
and old specification digests are unchanged.

`JobTerminalSummary` adds nullable `reconciliation_digest`, defaulting to null
when reading predecessor JSON. Original run/exit/result digest must be all present
or all absent. A reconciliation digest is mutually exclusive with that original
tuple and cannot carry an invented report/transaction list. A queued cancelled
job can have neither. New serializers emit the explicit nullable field; the
predecessor outcome fixture remains in the format-drill provenance. Native
migration compatibility prevents an old binary from opening this writable schema.

`JobAggregateOutcome` version1 contains job/command/state/completion, required
nullable `retry_of`, items, bounded attempts, reconciliation digest and explicit
original availability. Each attempt carries its own frozen work/fingerprint and
original digest/report metadata. Each item binds its ordinal/pin, source attempt,
publication and evidence digest. Sources distinguish unresolved, original attempt,
exact publication and no publication. `whole_job`, `partial_only`, `not_produced`
and `expired` describe committed original availability; they do not guess whether
unrecorded execution happened. An aggregate is not a domain Envelope.

Cancellation and recovery events are typed additions to JobEvent: cancellation
binds action_id and requested/cancelled state; recovery binds attempt/epoch,
hold/retry_ready/adopted/cancelled action and nullable evidence digest. Action
requests explicitly require schema1/jobs-v1 and only a job/source-job ID.
Cancellation acceptance contains its action ID and current job header.

Migration10 appends immutable schedule versions, current heads, imported source,
due decisions and native due/job binding. It preserves the first nine migration
identities. Due uniqueness and reciprocal admission/cursor guards prevent a
committed firing without its job/binding/first event or consumption interval.
Current schedule DTOs explicitly require schema1. A complete definition contains
Sync request, calendar, enabled and paused; CAS uses expected_version (0 creates).
Imported source retains exact bounded nonsecret text and SHA256, independently
of its optional converted definition. Import creates disabled desired state.

Calendar JSON contains daily/weekly cadence, exact minute HH:MM, ordered unique
ISO weekdays for weekly, explicit bounded IANA key, gap skip, first fold, and
skip/latest misfire policy. Host timezone availability is a runtime qualification,
not an ambient dependency of pure JSON validation. Schedule decisions bind exact
revision, UTC due/covered interval, admitted job/intent or explicit skipped state,
and protected qualification generation. These observations cannot reopen that
qualification. Global logical usage charges all action/recovery/schedule state.

Golden shapes: [attempt work](../tests/fixtures/schemas/frozen-attempt-work.json),
[aggregate](../tests/fixtures/schemas/job-aggregate-outcome.json),
[cancellation event](../tests/fixtures/schemas/job-cancellation-event.json),
[recovery event](../tests/fixtures/schemas/job-recovery-event.json),
[desired schedules](../tests/fixtures/schemas/job-schedules.json) and
[due decisions](../tests/fixtures/schemas/job-schedule-decisions.json).


### Authority transition formats

The private authority artifacts have independent strict schema1, with unknown
fields and coerced versions refused. They are protected maintenance inputs and
evidence, not browser DTOs, credentials or permission to execute. A stored
readiness flag, attestation or selection identity never replaces fresh process
fencing and protected deployment qualification. See the
[transition runbook](database-authority.md).

| Artifact | Contents and boundary |
| --- | --- |
| [Source plan](../tests/fixtures/schemas/authority-source-plan.json) | Explicit legacy configuration/store/observation/export paths and declared intent-format support. No implicit source discovery or execution command. |
| [Import delegation](../tests/fixtures/schemas/authority-delegation.json) | Root proposal/guard digests, current configured stable Basic subject, protected source reference and the exact `config-write/import` public grant projection. No password, username or token-derived identity. |
| [Legacy record](../tests/fixtures/schemas/authority-legacy-record.json) | Exact original identity, schema, UTF-8 bytes/digest/count, nullable original result, coarse original principal/key namespace and explicit known/unknown outcome. Scheduled handles omit raw secret-bearing bytes and retain protected backup references. |
| [Inventory](../tests/fixtures/schemas/authority-import-inventory.json) | Ordered unique source records, configuration projection, exact source plan/file facts and their combined digest/count. Optional private export; it grants no import authority. |
| [Host attestation](../tests/fixtures/schemas/authority-host-attestation.json) | Independently protected profile, source, export and original backup identities/references. Verification authenticates original bytes; a pending or uncertain operation cannot become success. |
| [External marker](../tests/fixtures/schemas/authority-marker.json) | Frozen/selected/restore/downgrade phase, immutable transition ID, required nullable selection and restore/execution IDs. The nested selection binds archive/controller/original owner inode/bootstrap/generation/native schema/import-verification digest. |
| [Backup manifest](../tests/fixtures/schemas/database-backup-manifest.json) | Exact native archive/controller/original owner inode/bootstrap/checksum chain, required nullable selection/generation/execution/fence identities, whole-image digest/size and ordered table row counts/digests. The pre-import native identity can precede authority selection. Verification requires the actual complete image and bootstrap, not a matching UUID alone. |
| [Prepared restore](../tests/fixtures/schemas/database-restore-prepared.json) | Exact paused generation/restore/execution/transition IDs, preserved claim high-water, image/backup/selection digests and ordered original main/sidecar device/inode/size/digest identities. This sealed filesystem handoff is resumable evidence, never permission to release a hold. |
| [Original-store backup manifest](../tests/fixtures/schemas/database-source-backup-manifest.json) | Exact source inventory digest, bounded original-file identities, sizes/digests and private backup members. Raw credentials and protected original host records remain in the root-only backup directory. |
| [Root proposal](../tests/fixtures/schemas/database-root-proposal.json) | Fixed transition kind/identity, protected bootstrap and server configuration digests, original/native source witnesses, backup destinations, nonsecret import delegation and root qualification provenance. Root persists this intent before closing the external barrier. It supplies no reusable stopped-owner proof. |
| [Service proposal](../tests/fixtures/schemas/database-service-proposal.json) | Exact root proposal digest, native transition/selection and database identity, verified whole-image backup/logical digest, and nullable restore/execution identities. Root independently verifies the closed service result before publication. |

The protected marker and maintenance proposals use compact sorted ASCII JSON plus
one final newline for their exact-byte witnesses. This private control representation
is independent of the pretty archive JSON convention in §1. The golden files use
the shared pretty serializer to exercise the same strict model grammar; they do not
grant authority or substitute for exact runtime artifact bytes.

Native migration11 appends the immutable import ledger, source evidence,
permanent original namespaces, configuration/schedule import seals, verification
and one selected authority state. The first ten accepted migration identities
remain unchanged. Configuration initialization and its provenance are one native
commit. Unknown legacy outcomes stay inert; no original route/digest becomes a
runnable job. Imported schedules remain disabled.

Native migration12 binds the original local owner-lock device and inode in one
immutable lineage row and appends restore scopes, qualifications, decisions and
completion seals. Already migrated opens require that exact lineage. Its private
backup identity explicitly carries a nullable owner device: required for native12,
null for supported earlier images. The outer marker schema and nested selection
grammar remain unchanged. Restoring cannot rewrite lineage or reset claim epochs.

Each original source/result is at most8MiB, cumulative original bytes at most
512MiB. Accounted UTF-8 record/raw/result storage plus row overhead has a separate
native1GiB ceiling. Import evidence is separate from the operational job256MiB
budget. Other imported families and transitions have finite native row bounds.
Larger custom legacy stores require a reviewed nondestructive reconciliation;
these limits never authorize deleting history to fit.

The marker's schema is independent of the nested SQLite schema version. Its first
publication creates the final path exclusively and fsyncs the parent before the
body; an empty or partial marker therefore remains a closed barrier. Later
publications replace atomically under the live transition guard. Repair preserves
original partial bytes/inode and requires the exact prepared transition and fresh
source/native verification. Unknown complete/future marker JSON is never repaired
as a known interruption. Restore and downgrade cannot clear this barrier to revive
old writers. The golden examples are inert grammar fixtures, not qualified
transition evidence.

## Storage target compatibility boundary

The [target resource contract](storage-targets.md#identity-and-compatibility) adds
independent control-plane identity without widening archive JSON. Sentinel,
manifest, ref, journal and report bytes retain their schema, UUID and target-local
relative path bases. The original `default` target is adopted without rewriting
them. Accepted SQL migrations and historic frozen-job digests remain unchanged;
new target specs and placement authority require appended migrations and selected
marker requalification. Legacy schema-1 intent is interpreted only at the original
adopted target. New transport versions must bind exact target/spec and publication
identity; unknown scopes refuse. SQL backup target references do not contain NFS
payloads or grant host mount authority.

### Native issuer artifact approval

The protected `state/issuer-artifact.json` is canonical ASCII JSON with sorted
keys, compact separators and a final newline, up to 16 KiB. Both versions
require `kind="storage-provider-issuer-artifact-approval"`, `profile="native"`,
`controller_id`, `selection_digest` and `artifact_sha256`. Integer
`schema_version=1` requires exactly those fields and the version, and selects
an empty supplementary group vector.

Integer `schema_version=2` adds exactly one object named `systemd_principal`.
It contains `supplementary_groups="primary-gid-only"`, integer `service_gid`
from 1 through 4294967294, the exact `unit` matching
`hfcache-api-test-<12 lowercase hex digits>.service`, and `epoch_sha256` of
the retained selection marker bytes. The issuer requires a raw group list
containing that GID exactly once. Selection and artifact digests and the
epoch hash are lowercase SHA-256. The protected broker independently pins
the selected live service, its manager invocation and its executed artifact.
An older reader refuses schema 2. The format has no archive or SQL migration.
The [schema-1](../tests/fixtures/schemas/private/storage-provider-issuer-artifact-approval.json)
and [systemd schema-2](../tests/fixtures/schemas/private/storage-provider-systemd-issuer-artifact-approval.json)
fixtures use the same example artifact.

### Native issuer artifact manifest

The protected `issuer-artifacts/<artifact_sha256>/artifact.json` is canonical
ASCII JSON with sorted keys, compact separators and a final newline, up to
4 MiB. All three versions have exactly `schema_version`,
`kind="storage-provider-issuer-artifact"`,
`runtime_profile="cpython-3.14.6-cs10-x86_64-c-v1"`, `wheel_sha256`,
`lock_sha256`, `entries` and `os_loader`. The loader object has exactly
`profile`, `files`, `links` and `cache`. Its fixed file roles and cache each
declare exactly `bytes` and lowercase `sha256`. The fixed cache path is
`/etc/ld.so.cache`. Each version requires `/etc/ld.so.preload` to be absent.

Integer `schema_version=1` selects only `cs10-x86_64-c-v1`. Integer
`schema_version=2` selects only `cs10-x86_64-c-20260724-v1` and requires a
protected schema-2 native issuer approval. Integer `schema_version=3` selects
only `cs10-x86_64-c-20260629-nss-systemd-v1` and requires the same named
native test-service approval bound to its own manifest digest and epoch. The
operator payload fixture continues to require manifest schema 1.

| Role | Fixed path or alias | Schema-specific values |
| --- | --- | --- |
| `libc`, `libm`, `librt`, `libutil`, `libdl`, `libpthread`, `loader` | `/usr/lib64/libc.so.6`, `/usr/lib64/libm.so.6`, `/usr/lib64/librt.so.1`, `/usr/lib64/libutil.so.1`, `/usr/lib64/libdl.so.2`, `/usr/lib64/libpthread.so.0`, `/usr/lib64/ld-linux-x86-64.so.2` | Same paths in all three schemas |
| `libgcc_s` | Regular file in `/usr/lib64/` | Schemas 1 and 3 `libgcc_s-14-20260629.so.1`, schema 2 `libgcc_s-14-20260724.so.1` |
| `nss_systemd`, `libcap` | `/usr/lib64/libnss_systemd.so.2`, `/usr/lib64/libcap.so.2.69` | Schema 3 only |
| `libcap` alias | `/usr/lib64/libcap.so.2` | Schema 3 only, relative target `libcap.so.2.69` |
| `lib64` alias | `/lib64` | Relative target `usr/lib64` in all three schemas |
| `libgcc_s` alias | `/usr/lib64/libgcc_s.so.1` | Relative target equal to the schema's `libgcc_s` basename |

Approval pins the exact manifest bytes, including the loader profile, file
digests, alias targets and cache digest. The capture compares those bytes to
the approved digest before using the profile for OS file custody. Unsupported
versions, mixed profiles and aliases, and captured byte mismatches refuse.
The manifest has no archive or SQL migration. Private
[schema-1](../tests/fixtures/schemas/private/storage-provider-issuer-artifact-manifest.json),
[schema-2](../tests/fixtures/schemas/private/storage-provider-issuer-artifact-manifest-v2.json)
and [schema-3](../tests/fixtures/schemas/private/storage-provider-issuer-artifact-manifest-v3.json)
examples exercise the three versions.

### Storage authority and placement resources

The storage extension appends checksummed native SQL migrations after the accepted
authority chain. Stable storage IDs, immutable specs, current target/default
versions, desired Library placements, observations and job storage scopes are
authority. They participate in complete database backup/restore comparison.
Recorded health remains a time-qualified observation, never current byte proof or
write permission.
Existing `targets`, catalog placements and publication-evidence tables retain
their derived compatibility role; preserving them alone is not a storage-authority
backup. No migration rewrites accepted sentinel, manifest, reference, report,
journal or historical job-specification JSON/digests.

An adopted original spec explicitly records `kind="adopted-unbound"`, stable
`target_id="default"`, its initial spec version, original archive UUID and
validated protected bootstrap root. This is migration provenance, not an invented
NFS source or ready mount. A fully bound spec has `kind="host-nfs-v1"`, an exact
immutable target snapshot and approved binding ID. Only the original target
retains its protected original root. The snapshot distinguishes target/spec,
archive UUID, provider version, protected provider-policy version/digest,
server/export/options and capacity-domain/policy version. Private roots and
complete policy/spec bodies are not public target DTOs.

A job storage scope records `job_id`, exact `spec`, `snapshot_digest`,
`provenance` and `recorded_at`. Its digest uses the versioned storage-spec domain
and canonical shared serializer. Provenance is `admitted` for atomic admission
or `adopted-history` for truthfully attributed historical original scope; migration
does not claim the old job observed an export that was unknown. New scope capture
and its consistency seal commit with admission before acknowledgement and enter
coalescing identity. Historical job intent remains unchanged. A later target
rename, default selection or Library destination edit cannot update the scope.

Desired destination belongs to the immutable Library version, independently of
actual publication membership. A new entry, version, target reference and audit
commit together or not at all. Actual copies retain target/archive UUID, SHA,
publication ID and manifest digest with their own observed membership and
availability. One repository can have two copies of the same revision without
becoming two repository identities. Tombstones, retirement and default changes
preserve historical references; they never cascade artifact deletion.

The public [v3 resources](api.md#storage-resource-profile) keep the existing outer
schema1 `ReadResponse`, while their payloads are selected through the explicit
`storage-targets-v1` profile. Resource/spec/default versions are safe positive
integers; Library creation alone accepts expected version0. Unknown fields or
unsupported scopes refuse. Old schema1 interchange has no placement field, so
legacy paths refuse rather than export away or reset nonoriginal intent. The
original target remains the compatibility scope for v1 commands, v2 indexed
reads, saved UUID pins and historical unqualified identities.

The protected provider-policy JSON is an independently validated schema1 allowlist
described in [configuration](configuration.md#protected-approved-binding-policy).
Its canonical versioned digest identifies the policy frozen into a bound spec;
neither possession of that digest nor a recorded health observation grants host
authority. Optional binding fields `archive_subdirectory` and
`allow_initialization` select a protected relative archive child and distinct
initialization permission. Their defaults (`null` and `false`) are omitted during
serialization, preserving all pre-extension canonical policy/spec identities.
Nondefault values are covered by the policy digest and require a new immutable
policy version. The original binding permits neither extension. See decision
[175](adr/decision-175.md). Complete SQL backups contain resource references and history, not NFS
bytes, mounts, provider privileges or NAS configuration. A selected schema upgrade
retains the protected drained transition and exact-checksum barrier in the
[authority runbook](database-authority.md); opening a newer binary cannot bypass it.

The private upgrade handoff adds two independently versioned schema1 JSON formats:
[root proposal](../tests/fixtures/schemas/database-upgrade-root-proposal.json) and
[service proposal](../tests/fixtures/schemas/database-upgrade-service-proposal.json).
The root proposal binds the exact old selection, complete retained preimage,
bootstrap, target migration-checksum suffix, protected output paths and current
qualification digests. The service proposal binds that root proposal, the exact
new schema selection and verified final-image digest. Neither artifact serializes
permission to run: every phase requalifies live custody, fencing and stopped owners.
Boolean, floating, omitted and unsupported format identities refuse. Preserve all
original and partial proposals/images after interruption. Their golden examples,
like the [provider policy](../tests/fixtures/schemas/storage-provider-policy.json),
illustrate strict grammar only and grant no installed or storage capability.

Provider schema1 examples additionally cover an approved
[subdirectory policy](../tests/fixtures/schemas/storage-provider-policy-subdirectory.json),
an exact [validation request](../tests/fixtures/schemas/storage-provider-request.json),
a separately confirmed
[initialization request](../tests/fixtures/schemas/storage-provider-initialize-request.json)
and an [operation observation](../tests/fixtures/schemas/storage-provider-operation.json).
The private request freezes target/spec and provider-policy identities plus the
complete product-policy body, its version and explicit publication mode. Every
nested product-policy field is required in this private format; defaults and
coercion cannot replace admitted values. HTTP submissions carry
expected resource/spec versions and action, never a policy body or host path.
Their scoped initialization confirmation must match target/spec/digest/UUID and
cannot override protected permission. Running/uncertain observations are
nonterminal; a successful observation requires matching outcome evidence.

The private provider transport frames bounded canonical JSON with a four-byte
big-endian length: at most2MiB per request and64KiB per reply. Closed commands are
`execute`, `observe` and `drain`. Controller/operation/owner/request-digest scope is
explicit. `execute` carries the exact frozen request; observation/drain cannot
supply replacement effect inputs. Duplicate keys, nonfinite/nonnumeric coercions,
unknown fields and malformed/oversized frames refuse before effects.

Native receipt phases are `accepted`, `running`, `uncertain`, `observed` and
`refused`; they are distinct from SQL operation states. Optional canonical private
evidence is bounded to32KiB and has an exact transport SHA256; the observation's
evidence digest retains its separate semantic domain. A receipt contains no
serialized stopped capability. Internal initialization-control purpose and derived
parent mount paths cannot enter through any wire field. See
[provider custody](storage-provider.md#keep-blocked-work-owned).

Private [new-child creation facts](../tests/fixtures/schemas/private/storage-created-child.json)
have required integer `schema_version=1`. The closed canonical object binds exact
operation/request/target/archive identity, approved parent source/mountpoint and
subdirectory, creation nonce, observed endpoint/FSID, root/child inode identity,
child owner and creation timestamps, and both mount-view IDs. Its domain-separated
digest protects retained provenance; neither the bytes nor a parsed object grant
initialization permission. The final initializer additionally requires live
creator-drain/control-release custody and the same still-empty created inode.

The private [payload launch document](../tests/fixtures/schemas/private/storage-provider-launch.json)
has independent integer `schema_version=2` and exactly `uid`, `gid`,
`interpreter`, `manifest_fd`, `lock_fd`, `parent_pidfd`, `read_paths` and `helpers`.
Version1 component-launch records remain historical and are refused by the new
stage; they cannot select an unsandboxed fallback. Its own canonical
representation uses sorted compact JSON with one newline. Identities and distinct
descriptor numbers are strict positive integers; the protected launcher supplies
the approved absolute interpreter. Public provider requests cannot supply these
fields. Root captures this single-link0400/0440 local file and passes a readonly
descriptor. FD numbers are process-local; retained JSON cannot reconstruct a
launch, guard, original lock or stopped capability. The fixed stage waits for
cohort attachment before reading it, drops privileges before its second gate,
and execs only the fixed payload worker with an isolated interpreter and clean
environment. Sorted unique approved code/runtime paths are mandatory. `helpers`
has exactly the native protocol, mount parser and sandbox source names, each with
a distinct inherited readonly descriptor and SHA256. The stage checks local,
Root-owned single-link0400/0440 sources and captures every body before compiling
any helper. It imports no application package as Root. Narrow kernel metadata
reads and read-only entropy device1:9 are fixed controls; any archive write rule
requires exact current NFS proof for the frozen target. Missing mounts grant no
local-directory write rule. This internal format grants no new CLI/API surface.

The separate protected program configuration has integer `schema_version=1`
and exactly `controller_id`, `selection_digest`, `profile`, `stage`, `interpreter`,
`read_paths` and `helpers`. `profile` is `native` or `rootless` and must match the
same selected bootstrap. `stage` has exactly `path` and lowercase `sha256`;
`helpers` has the same three fixed source names, each with those two fields.
Paths are canonical absolute approvals, with1–32 sorted unique read paths and
distinct stage/helper locators. Local Root-owned single-link0400/0440 files and
their exact bytes/metadata are retained before any source descriptor is lent.
The fixed Root interpreter executes `/proc/self/fd/<stage_fd>` with the private
`--stage-fd` argument; the stage verifies that inherited input and closes it before
application exec. Public requests and SQL backups cannot create this approval or
reconstruct its live descriptor custody. See [provider security](storage-provider.md).

The distinct [privileged-helper program configuration](../tests/fixtures/schemas/private/storage-provider-helper-program.json) has integer
`schema_version=1` and exactly `controller_id`, `selection_digest`, `profile`,
`backend_profile`, `stage` and `helpers`. The fixed backend identity is
`linux-nfs4.2-tcp-sys-v1`; no privileged interpreter field is accepted.
`stage` has exactly absolute canonical `path` and lowercase SHA256 `sha256`.
`helpers` has exactly `authority_guard`, `storage_mounts`,
`storage_provider_protocol`, `storage_provider_bootstrap`,
`storage_provider_cgroup`, `storage_provider_helper_cgroup`,
`storage_provider_helper_filter` and `storage_provider_nfs4_arguments`, each with
the same path/digest fields. Stage/helper paths and physical source inodes must
be distinct. The exact selected bootstrap/controller/profile, Root-owned local
single-link0400/0440 configuration and all source bytes/metadata are retained
before any descriptor is lent. This is separate from the unprivileged launch2
format and from any actual privileged launch, target/address custody or effect
grant. Source approvals cannot be restored from SQL backup or reconstructed as
live process/gate capabilities. [Decision180](adr/decision-180.md) retains the
independent program, containment, pin-survival and backend qualification boundary.

The separate [ordinary managed mount source profile](../src/hfcache/storage_provider_helper_effect_stage.py)
has integer `schema_version=1`, `kind=storage-provider-ordinary-mount-program`,
and `phase=mount-archive`. Its remaining fields are `controller_id`,
`selection_digest`, `profile`, `backend_profile`, `libc_sha256`, `stage`
and `helpers`. The profile is sorted compact JSON with one final newline.
The fixed backend is `linux-nfs4.2-tcp-sys-v1`. The lowercase libc SHA256
is approved for the fixed `/usr/lib64/libc.so.6`; installed library
validation remains part of the later worker qualification.

Each source has exactly an absolute canonical `path` and lowercase
`sha256`. The stage is named `storage_provider_helper_effect_stage.py`
and must match the distinct source identity fixed in the
[protected parent](../src/hfcache/storage_provider_helper_effect_program.py).
The helper map contains the eight helper-program1 roles and the exact
`storage_provider_nfs4_syscall` and `storage_provider_helper_stage`
roles, with matching source filenames for all entries. The selected
parent captures the protected local single-link0400/0440 approval and
source inodes, checks the exact bytes, and lends them read-only under
the existing 16KiB/2MiB/8MiB capture limits. The ordinary profile has
its own source owner. Launch and gate composition remain separate
requirements. The prepared/abort executor continues to take only its
original program owner. The ordinary preparation child has a separate
document and preparation-only filter.

The [ordinary unmount source profile version 2](../tests/fixtures/schemas/private/storage-provider-ordinary-unmount-program-v2.json)
uses integer `schema_version=2`, kind `storage-provider-ordinary-nfs4-unmount-program`
and phase `unmount-archive`. Its stage basename is
`storage_provider_helper_ordinary_unmount_stage_v2.py`. The approved configuration
continues to bind the selection, controller, libc, backend and the exact same
ordinary unmount helper roles. The immutable source digest and basename are
version-specific. The original decoder continues to require integer version 1
and its original source identity. Fresh execution and unmount readiness
require a protected version 2 owner. Its launch and output keep the version 1
wire forms, including the launch digest that commits the selected program's
configuration. A historical journal event cannot select or instantiate a
new owner.

The optional [registered initialization source profile](../src/hfcache/storage_provider_initialization_program.py)
uses the ordinary managed mount JSON fields and canonical encoding with integer
`schema_version=1` and kind
`storage-provider-registered-initialization-kernel-program`. It has three
separate approvals, each with its fixed `phase` and matching record basename
`mount-control`, `unmount-control` or `mount-created-archive`. The native
profile and ordinary backend remain fixed. The pinned stage is
`storage_provider_initialization_stage.py`. The ten ordinary dependencies
are joined by the exact `storage_provider_initialization_kernel_result`,
`storage_provider_helper_effect_stage`, `storage_provider_helper_ordinary_mount_stage`
and `storage_provider_helper_ordinary_unmount_stage_v2` sources. The selected
capsule binds the exact source bytes and libc digest for all three roles.
Capture requires the complete group or its complete absence. This source
profile neither changes the historical helper launch grammar nor carries
runtime effect or rollback authority.

The [version 2 cleanup approval](../tests/fixtures/schemas/private/storage-provider-prelaunch-cleanup-program.json)
also permits a registered prelaunch abort. The [version 2 compound report](../tests/fixtures/schemas/private/storage-provider-prelaunch-stopped.json)
binds `validation_json` to the broker's `ordinary-validation-not-started`
observation, the retired mount helper and the exact original mount dispatch.
It contains no validator identity. The SQL absence row holds the digest of
that predecessor event and the digest of the final fenced absence. Its failed
result has unavailable health. Older readers must refuse this report.

The [first-realization cleanup source profile](../tests/fixtures/schemas/private/storage-provider-failed-realization-cleanup-program.json)
has kind `storage-provider-failed-realization-cleanup-program` and phase
`unmount-failed-realization`. It uses the same version, canonical encoding,
bootstrap selection, libc and source limits as the ordinary source profile.
The stage is `storage_provider_failed_realization_stage.py`. The ten ordinary
preparation dependencies are joined by the separately pinned
`storage_provider_failed_realization_result`, `storage_provider_helper_effect_stage`
and `storage_provider_helper_ordinary_unmount_stage` roles. The last two
supply input and kernel geometry verifiers. The selected entry point remains
the cleanup stage.

The corresponding [private cleanup launch](../tests/fixtures/schemas/private/storage-provider-failed-realization-cleanup-launch.json)
has version 1 and kind `storage-provider-failed-realization-cleanup-launch`.
Its inner helper launch retains the canonical managed `execute/realize`
message, dedicated phase and operation-named helper cgroup. Alongside the
ordinary preparation fields it carries `context_digest`, `mount_dispatch_digest`,
`validation_event_digest`, `validation_report_digest`, `retained_digest`,
`retained_sequence`, `retained_json`, `underlay_geometry_digest`,
`mounted`, `underlay`, `ancestry` and `approved_ipv4`. The child recomputes
the compact journal event digest from the canonical running retention receipt,
sequence and exact validation-event predecessor. The receipt ties the original
request, program configuration, mount ID and both original underlay views
to the failed validation. Only the owning parent can prove current custody,
stop the validator and release the effect gate.

The fixed descriptor pairs are launch, stage, loader, attachment, effect,
ready, result and geometry. Attachment requires byte `1` and EOF. The child
prepares the ordinary no-follow ABI for the authorized path and checks its
complete descriptor inventory, including the libc and thread-status files.
The 140-byte prepared frame starts with ASCII `FCP1`, followed by the raw
32-byte request, admission, launch and retained-event SHA256 digests and the
unsigned 64-bit big-endian mount ID. Only `H` followed by EOF grants one
attempt. The 142-byte raw return has the same layout with ASCII `FCR1` and
one additional unsigned 16-bit big-endian value. Zero records a successful
return, 1–4095 a Linux errno, and 65535 an unknown outcome. The parent requires
the exact scope, length and EOF on each corresponding owned pipe. Observation
of either frame grants no SQL publication authority.

The separate [privileged-helper launch document](../tests/fixtures/schemas/private/storage-provider-helper-launch.json) has integer `schema_version=1`
and exactly `phase`, `message_json`, `bootstrap_path`, `bootstrap_sha256`,
`program_fd`, `program_sha256`, `stage_fd`, `pin_fd`, `donor`, `target`, `cgroup`
and `helpers`. Its bytes are sorted compact JSON with one newline. `message_json`
retains the canonical unframed native message: sorted indented JSON with one
newline. It is not a framed transport record; the stage reconstitutes and checks
the exact native message before authorization. `donor` has
exactly `pid`, `start_ticks`, `pidfd` and `lock_fd`; the last number belongs to the
donor's descriptor table. `target` has exactly `fd`, `path`, `identity`,
`parent_identity` and `mount_id`, binding the actual inherited local directory
descriptor to its approved path and retained dev/inode/mode/uid/gid tuples.
`helpers` has the same eight source names, each with exactly `fd` and `sha256`.
All child descriptor slots are distinct, including program/stage/pin/pidfd/target;
the external launch/attachment/effect/ready descriptors must also be distinct.
The four private phases are `mount-archive`, `mount-control`, `unmount-control`
and `unmount-archive`, retaining the exact canonical execute message and immutable
intent. Grammar acceptance grants none of those actions. The producer and fixed
stage must separately prove current protected bootstrap/program/source, exact
phase/request, original pin/donor, target/address/inventory and all required drain
custody. No public route or restored JSON can supply live descriptors or release
a gate. Unprivileged payload launch2 remains a separate format.

The ordinary preparation document is a Root-owned local readonly file of
at most 4MiB. It has integer `schema_version=1`,
`kind=storage-provider-ordinary-mount-preparation`, `launch`, `extra_helpers`,
`boot_id`, `epoch_digest`, `intake_digest` and `admission_digest`.
Its bytes are sorted compact JSON with a final newline. `launch` is the
helper-launch1 object above, with `phase=mount-archive` and a managed
`realize` request. `extra_helpers` contains only
`storage_provider_nfs4_syscall` and `storage_provider_helper_stage` with
the same `fd` and `sha256` role fields. The boot must match protected
bootstrap and the epoch digest matches the exact selected epoch. The intake
and admission digests are parent correlation facts. They carry no standalone
complete-context or release authority.

The fixed entry separately receives the launch, stage, attachment, effect
and status descriptors in that order. The child holds each source role
distinct from other inputs and checks the protected readonly capture before
compiling the closed helper set. One attachment byte1 followed by EOF
permits preparation, and attachment EOF alone exits without an observation.
`P` reports checked inputs under the preparation-only filter. Effect
EOF exits without an effect and every supplied effect byte refuses. Root
must separately prove the exact stopped cohort before retiring custody.

The separately captured mount-mode entry reports readiness with one exact
104-byte frame. It contains ASCII `OMP1`, the 32-byte request, journal
admission and protected launch SHA-256 digests in that order, and four
bytes for the prepared IPv4 address. Accept the frame only with authentic
ready-channel EOF, the exact expected scope and a nonzero address.
Address approval, live registered authority and release still require
independent proofs. The preparation-only entry continues to report `P`.

An ordinary effect-capable stage has a separate private raw return frame.
The exact 102 bytes are ASCII `OMR1`, the 32-byte request, journal
admission and protected launch SHA-256 digests in that order, then an unsigned
two-byte big-endian code. Code zero reports a raw successful return, 1–4095
carry Linux errno, and 65535 reports unknown. All other codes refuse. The
parent requires the single frame and EOF from its actual owned result reader.
Incomplete, overlong, missing, mismatched and unknown results keep custody
held. A matching frame contains no mounted physical identity, process fence,
SQL receipt or permission to retry. This format is separate from `P`.

The effect-mode readiness pipe carries `OMP1`, the same three digests and
four bytes of approved IPv4 address. Its 104-byte frame and EOF must agree
with the original frozen launch while the separate raw-result pipe remains
open and empty. A matching address frame does not release the writer.
Before an approved writer attempt, the parent appends one native
`running` event with message `ordinary-mount-effect-possible` and canonical
evidence containing integer `schema_version=1`, that exact `kind`,
`admission_digest` and `launch_digest`. This event records possible effect
and prevents dispatch replay across uncertain delivery.

The scoped raw return carries the syscall result only. The ordinary native
mount owner must join a separate actual worker `O_PATH` root through procfs.
The saved mount ID, address, binding, child descriptor, private parent
descriptor anchor and live process identity must agree with the dual mount
views and retained manager reservation. Holding that descriptor does not
add fields to `OMR1` or prove filesystem readiness.

The distinct [operator fixture plan](../tests/fixtures/schemas/private/storage-provider-fixture-plan.json)
has integer `schema_version=1` and exactly `plan_id`, `boot_id`,
`backend_profile`, `program_profile_sha256`, `service_uid`, `service_gid`,
`bindings` and `limits`. Plan ID is12lowercase hex characters, boot ID a lowercase
UUID, profile the fixed `linux-nfs4.2-tcp-sys-v1`, and program approval a lowercase
SHA256. Service IDs are nonroot unsigned32 identities excluding the sentinel ID.
One or two bindings are sorted unique server/export pairs with no lexical
same-server export overlap. Each has exactly `server`, `export`, sorted unique
`mount_options`, `capacity_domain` and positive `capacity_policy_version`.
Bindings share one capacity identity/version and require explicit4.2, rw, hard,
nosuid, nodev and noexec, optionally nconnect4. Actual alias/binding proof remains
separate. Positive `limits` has exactly `max_bytes`, `max_files`, `max_attempts`
and `max_custody_bytes`, with ceilings64MiB/1024/32/16MiB. Plan bytes are bounded
16KiB. `max_attempts` bounds logical fixture admissions; cleanup helpers retain
the original admission and have their separate three-helper/step/event budgets.
Paths, credentials, program/library selectors, Library IDs and test flags
are forbidden. The canonical factory is `storage_provider_fixture_plan()` in
`tests/fixtures/examples.py`.

Private fixture plan schema 2 retains those fields and adds only
`payload_artifact_sha256`. Its lowercase SHA-256 pins the independently bounded,
immutable application runtime at `custody/artifacts/<digest>`. The application
artifact manifest and inventory describe the exact interpreter, sources, and
native loader closure. The digest conveys no launch or storage authority. A
separate live reservation covers both bindings and every admitted phase before
an effect. Schema 1 retains its control-only mount and cleanup scope.

Private [fixture plan schema 4](../tests/fixtures/schemas/private/storage-provider-fixture-export-probe-plan.json)
retains the payload digest and adds `export_probe` with exactly `server_ipv4`,
`client_ipv4`, `server_fsid` and `root_inode`. Both IPv4 addresses are canonical
and nonzero. The NFSv4 filesystem ID carries both 16-digit lowercase hexadecimal
components. The positive inode fits an unsigned 64-bit integer. One direct
test binding, `max_attempts=1` and `max_bytes=1` are required. The reserved
payload can issue one directory create and write zero bytes of file contents.

The [export mkdir receipt](../tests/fixtures/schemas/private/storage-provider-fixture-export-mkdir.json)
carries schema 1 and kind `operator-fixture-export-mkdir`. It binds the
admission and control-capture digests, generated name, source, checked server
and client addresses, full filesystem ID and parent identity. The recorded
`mkdirat` requests mode 0750. A successful return of zero has errno zero and
a six-field child identity. A return of -1 has the kernel errno and null child
identity. Both forms record absence before the attempt and the observed
absence or presence afterward. The CREATE_CHILD return and observation
reference SHA-256 of the canonical receipt prefixed with
`hfcache-fixture-export-mkdir-v1` and a NUL byte. Its fence retains the exact
process and capture. Archive mount requires a separate creation record kind.

Protected fixture paths derive only from that plan identity: custody under
`/var/tmp/hfcache-stage3-fixture-<plan_id>`, managed points under
`/run/hfcache-stage3-fixture-<plan_id>/managed/binding-<index>`, and the preexisting
service-owned0600 lock at `custody/fixture.lock`. Capturing the Root-local
readonly plan and acquiring the distinct actual fixture OFD lease grant no
execution, initialization, ordinary Library inventory or adoption capability.
See [decision181](adr/decision-181.md); missing paths are never created as a fallback.

Private [fixture admission](../tests/fixtures/schemas/private/operator-fixture-admission.json)
and [fixture event](../tests/fixtures/schemas/private/operator-fixture-event.json)
use a compact canonical JSON envelope with exactly `body` and `sha256`; the
digest covers the canonical body. Each whole frame is bounded16KiB. Admission
kind `operator-fixture-admission` binds schema1, exact plan/profile/boot,
attempt/index, full approved binding/options/capacity-domain, derived target,
preallocated unpredictable child/new archive UUID, actual owner PID/birth and
original lease observations. Decoding uses the same closed binding grammar as
the protected plan. Parsed records cannot construct current admission custody.

Event kind `operator-fixture-event` binds schema1, exact attempt, sequence,
previous canonical digest and closed typed phase facts. Actions are mount,
create-child, initialize, inspect, validate, unmount or transfer. Phases are
planned, attached, prepared, dispatching, returned, observed, fenced, retained
or transfer. The twelve-step/ninety-six-event ledger permits each phase at
most once per step. Whole-step process facts remain fixed; preparation and
dispatch require the same nonzero IPv4 and preparation evidence digest even
across retention. Retention also requires evidence. Unknown result data cannot
invent a returned status or errno. Fenced/transfer facts are not capabilities.

Reserve `16384 + 96*16384 = 1589248` bytes per admission before dispatch so
return/observation/fence evidence still fits. The plan's32-attempt/16MiB limits
are ceilings, not a promise that32 full reservations fit. One unreconciled
admission blocks another; neither valid history nor a transfer fact clears that
hold. Unknown, pending or partial files remain retained.
Canonical factories are `storage_provider_fixture_admission()` and
`storage_provider_fixture_event()` in `tests/fixtures/examples.py`.

Same-plan completion has no new durable format. Only successful final closure
of the exact actual SDK owner may mint `CompletedFixtureOwner`, joining the
original plan, lease, journal, immutable admission, process/birth and private
native key. All retained executions require real native fences, both output
EOFs and known closed inputs; every resource must actually be cancelled or
durably absent. Producer records/producer are known closed, original fixture
lease remains held and source/namespace custody is known. Transfer to another
owner is not an accepted shortcut. A current business hold may permit this
retained completion; it grants no new effect or admission.

The same journal retains a finite native completed-owner registry, maximum32,
keyed by exact attempt/body identity. A next admission requires every prior
history admission to match its actual registry owner and the current protected
plan/lease to validate. Completed old admissions cannot restart work; their
registry proofs remain valid independently of the mutable current-admission
pointer. A new journal/store wrapper or process has no such native registry
and cannot infer completion from FENCED/TRANSFER/absence JSON. No caller list,
boolean, parsed token or new plan reconstructs this authority.

Retain every historical admission/event/input byte and attempted name. Only
actual completed owners permit charging historical actual bytes plus a fresh
full future reservation, within unchanged logical-count, event/file and byte
ceilings. A renewed producer accounts for all old input bytes before its new
four-scope reservation. New event sequence/step initialization is scoped to the
new immutable attempt; old events remain charged. Failed new publication holds
its new history without deletion or replay. Repeat final closure returns the
same actual completion owner and cannot complete another scope.

The separate [protected fixture-program profile](../tests/fixtures/schemas/private/operator-fixture-program.json)
has integer `schema_version=1`
and exactly `backend_profile`, `libc_sha256`, `stage_sha256` and `helpers`.
The backend is fixed `linux-nfs4.2-tcp-sys-v1`; all digests are lowercase SHA256.
`helpers` maps exactly these fourteen names to source digests: `authority_guard`,
`storage_mounts`, `storage_provider_protocol`, `storage_provider_bootstrap`,
`storage_provider_cgroup`, `storage_provider_helper_cgroup`,
`storage_provider_helper_filter`, `storage_provider_nfs4_arguments`,
`storage_provider_nfs4_syscall`, `storage_provider_fixture_plan`,
`storage_provider_journal`, `storage_provider_fixture_journal`,
`storage_provider_fixture_outcome` and `storage_provider_helper_stage`.
No path, interpreter, command, credential, Library identity or plan digest is
selectable. The plan binds the exact whole profile bytes by its captured
`program_profile_sha256`; the profile omits the plan digest to avoid a hash cycle.
Profile, stage and source locations derive from the protected plan custody:
`program.json`, `sources/fixture-stage.py` and `sources/<helper-name>.py`.
The interpreter and libc locations remain fixed `/usr/bin/python3.12` and
`/usr/lib64/libc.so.6`. Limits are16KiB for profile bytes,2MiB per source and8MiB
total captured bytes. Source approval supplies neither qualified installed OS
closure nor a process/effect grant; every actual source is captured before any
future compilation. Ordinary helper-program1 remains independent.
The canonical factory is `storage_provider_fixture_program()` in
`tests/fixtures/examples.py`. Its concrete source owner loans all seventeen
actual readonly plan/profile/stage/helper descriptors in one tracked context,
including exact captured plan bytes, original pathname, full file stamp and
ancestry. A nested loan refuses while preserving its outer loan. Unqualified
descriptor identities and ambiguous closes retain uncertainty without closing
or retrying their numeric slots; repeated close cannot become healthy disposal.

Distinct native fixture recovery preserves all original plan, admission,
source, event and input bytes. Its private approval has integer
`schema_version=1`, `kind=operator-fixture-recovery-approval` and exactly
`plan_id`, `recovery_id`, `plan_sha256`, `capture_sha256`, `attempt_id`,
`admission_sha256`, `old_pid`, `old_start_ticks`, `program_sha256` and
`libc_sha256`. The plan ID has12 lowercase hex characters; recovery/attempt
IDs have32; digests have64. PID/birth are strict positive integers identifying
the expected original owner, never arbitrary process selectors. Compact sorted
JSON ends with one newline and is bounded16KiB. Duplicate/extra keys,
noncanonical bytes and scalar coercions refuse. Decoding grants no freezer,
descriptor-transfer, stopped, effect, absence or ordinary SDK authority.

Approval, program, inputs, ledger and captured recovery sources derive only
from the original custody root's `recovery/<recovery_id>/`. The one exclusive
`recovery.lock` instead resides directly under the original custody root,
independent of recovery ID. Separate IDs must contend on the same preexisting
Root-owned0600 inode. Original service-owned `fixture.lock` is never replaced
or reopened as a substitute for its actual original OFD. An actual qualified
kernel transfer preserves that OFD and its old flock creator separately from
the recovery supervisor. The additional recovery pin stays held in supervisor
and helper. No approval path or parsed field reconstructs either live owner.

Recovery program1 has exactly integer `schema_version=1`,
`kind=operator-fixture-recovery-program`, `backend_profile`, `libc_sha256`,
`stage_sha256` and `helpers`. Backend and interpreter/libc locations retain the
fixed ordinary fixture values. Helpers are exactly the fourteen fixture names
above plus `storage_provider_fixture_recovery_filter`. The original plan,
actual recovery approval, program, stage and fifteen helpers are captured as
nineteen distinct readonly descriptors before compilation. Approval bytes,
digest, full file stamp and ancestry are included in this actual source loan;
the approval's program/libc digests must match the captured profile. Bounds
remain16KiB per profile,2MiB per source and the smaller of8MiB or the original
plan's custody limit for the complete capture. Nested loans, unknown identities
and ambiguous closes refuse without closing or retrying an unknown numeric FD.
Source capture grants no effect or qualified installed OS dependency closure.

Recovery launch1 is a separate compact sorted JSON document with one newline,
bounded256KiB. It has exactly `schema_version=1`,
`kind=operator-fixture-recovery-launch`, `scope`, `old_admission_json`,
`approval_fd`, `approval_sha256`, `plan_fd`, `plan_sha256`, `program_fd`,
`program_sha256`, `helpers`, `original_pin_fd`, `recovery_pin_fd`,
`old_owner_pidfd`, `old_owner`, `supervisor`, `target`, `mount`,
`prepared_ipv4` and `cgroup`. Scope has exactly the original seven-field
mount-export `old_scope`, `recovery_id`, fresh `execution_id` and
`cleanup_number`2or3. The original consumed first cleanup is never reset;
failure to prove its exact count refuses recovery. `old_admission_json`
preserves the complete unchanged original canonical envelope. Helpers each
have exactly `fd` and `sha256`; the fixed fifteen names match the profile.

Old owner has exactly `pid`, `start_ticks`, `flock_creator_pid`,
`broker_cgroup`, `broker_identity`, `parent_cgroup` and `parent_identity`.
Supervisor has exactly its distinct `pid`, `start_ticks`, `original_pin_fd`,
`recovery_pin_fd` and `pidfd`. Target retains the original local underlay's
`fd` and complete `facts`; mount is the exact original full NFS4 mount row.
Endpoint is the original qualified IPv4, never new DNS. Cgroup derives under
the same original unit as `recovery-<recovery_id>-<execution_id>`. All child
descriptor roles are distinct, including the separate numeric launch/stage/
attachment/effect/ready/result arguments. The child captures actual approval,
plan, profile, stage and helper bytes before compiling any captured helper.
Copied descriptors, birth data or source hashes grant no native release.

Recovery prepared/outcome frames retain the four-byte network-order length,
compact sorted JSON plus newline and2048/2052-byte body/frame bounds. Both
have exactly integer `schema_version=1`, distinct
`kind=operator-fixture-recovery-prepared` or
`kind=operator-fixture-recovery-outcome`, `scope` and `launch_sha256`.
Preparation adds only `prepared_ipv4`; outcome adds only `status` and `errno`,
using returned-ok/returned-error/unknown and the ordinary errno rules. They
never supply a mounted root, original fence, durable absence or completion.
Actual parent custody and durable dispatch precede the single H+EOF. The
fixed child retains both pins and enters HOLD after raw unmount outcome.
Actual helper stop/join/pidfd exit, both output EOFs and empty cohort removal
remain separate prerequisites to independent durable absence and subsequent
old metadata-controller retirement; no timeout supplies those facts.

Recovery ledger1 uses compact sorted JSON plus newline, bounded16KiB per
record and32 records total. Each record has exactly integer
`schema_version=1`, `kind=operator-fixture-recovery-event`, `recovery_id`,
`approval_sha256`, original seven-field `old_scope`, positive `sequence`,
`previous_sha256`, `phase` and closed phase-specific `facts`. Its digest is
SHA256 of `hfcache-fixture-recovery-ledger-v1\0` followed by those exact bytes;
the first previous digest is64 zeroes. Publish each immutable numbered record
through exclusive pending creation, file fsync, no-clobber hardlink, directory
fsync and known pending-name retirement. Partial or ambiguous publication holds
the actual owner and never resets sequence, custody limits or cleanup budget.

Recovery's ledger and input publication directories use actual retained
readonly directory OFDs capable of fsync. Obtain each relative to its qualified
O_PATH directory, register before metadata, verify exact mount ID/inode/core
identity/ancestry and closed access flags, and retain known descriptor custody.
An O_PATH metadata descriptor itself is insufficient for directory fsync.
O_PATH metadata/cgroup/underlay roles retain their existing distinct semantics.

The protected initial-capture transition extension is limited to the exact
known first-event publication pair, no recovery helper/effect, and an actual
failed-actor fence. Both `00000001.json` and `00000001.json.pending` remain
unchanged aliases of the same Root0400 inode with precisely nlink2. A current
native one-use continuation may qualify that exact exception and existing
head/counter; no general hardlink, nonempty-ledger or history-to-capability
exception exists. Current ledger phases and32-event maximum are unchanged.
After actual fresh physical proof, retain sequence1/domain head and append
captured2 with the current inventory. Count both records and retain all prior
input/source/ledger history. New wrappers/processes cannot infer continuation.

Two sidecars use compact sorted UTF-8 JSON plus one newline, strict duplicate
and unknown-field refusal, exact runtime types and at most16,384 bytes each:
`initial-capture-transition.json` and `initial-capture-recaptured.json`.
Each is exclusive Root0400, single-link, file+directory fsynced. They are data
records, never a native owner/fence/lease/continuation or effect constructor.
Their hashes are domain-separated as specified below. No booleans or wire data
grant capability. Native publishers must compare their bounded bodies against
actual owner/token/kernel custody before publication; a codec cannot do so.

Reserve43 conservative future names/1,110,040 bytes before native acquisition,
including one16KiB temporary pending-name peak, plus three16KiB sidecars and
transition-lock name. Charge all existing roles once and actual retained
history; do not raise16MiB/1024 or reset event/helper counts. At most32 ledger
records and the original two remaining recovery helper numbers remain.

The additional file `initial-capture-transition-before.json` records the exact
pre-stop custody. It has the same 16 KiB canonical, exclusive Root0400 and
file/directory sync rules. Its digest domain is
`hfcache-fixture-initial-capture-before-v1\0`. Its 22 keys are
`schema_version` (integer 1), `kind` (`operator-fixture-initial-capture-before`),
`recovery_id`, `approval_sha256`, `old_scope`, `original_process`,
`failed_process`, `transition_process`, `failed_source`, `source`,
`failed_cgroup`, `physical_parent_identity`, `partial_record`,
`original_pin`, `inherited_recovery_pin`, `transition_lock`, `old_broker`,
`mount`, `underlay`, `views`, `fd_census` and `counters`.

`approval_sha256` in the before-stop file identifies the separate transition
approval. The two sidecars below retain the original recovery approval digest.
The before-stop file records the preserved pair as observed. Its publication
does not complete the earlier failed ledger-directory sync.

`failed_cgroup` contains `path`, `identity`, `parent_identity` and integer
`frozen: 1`. `old_broker` contains its `identity`, integer `frozen: 1`
and `hold_source_sha256`. `underlay` contains `identity`, `mount_id`
and `flags`. `views` contains `host_sha256` and `self_sha256`.
`fd_census` contains `failed_sha256`, `original_sha256` and `maps_sha256`.
Other projections use the existing sidecar shapes below. This is pre-stop
evidence and does not assert that a stop or effect occurred.

#### Initial-capture sidecar fields

- `old_scope`: existing exact7-field original mount-export outcome scope.
- `process`: exact `{pid,start_ticks}`, positive exact integers; no bools.
- `core5`: existing `[device,inode,mode,uid,gid]` Root-protected directory tuple.
- `pin`: exact `{identity,creator_pid,fdinfo_sha256}`; identity is existing
 6-tuple `[device,inode,mode,uid,gid,nlink]` of regular lock file, nlink1,
 mode0600. Original identity remains the approved service-owned inode; recovery
 and transition lock identities require Root ownership.
- `source`: exact `{capture_sha256,runner_sha256,owner_sha256,program_sha256,unit}`.
 Unit is bounded256-byte ASCII `.service` identifier derived by the native
 source profile; it is inert evidence, not a manager selector.
- `mount`: existing exact bounded full MountRecord projection.
- `views`: exact `{host_sha256,self_sha256}` of stable complete live tables.
- `counters`: exact `{ledger_events_used,max_ledger_events,recovery_helpers_used,max_recovery_helpers}`.
 Maxima are32 and2; helper use remains0 for these sidecars.

`initial-capture-transition.json` exact keys:

1. `schema_version` exact integer1.
2. `kind` exact `operator-fixture-initial-capture-transition`.
3. `recovery_id` existing32lowerhex, unchanged original recovery ID.
4. `approval_sha256` existing approved recovery bytes digest.
5. `old_scope` as above.
6. `original_process` actual original controller process.
7. `failed_process` actual failed recovery actor process.
8. `transition_process` actual long-lived replacement supervisor process.
9. `failed_source` as above.
10. `failed_cgroup` exact `{path,identity,parent_identity,state,fence_evidence_sha256}`.
 Path bounded256-byte derived unit cgroup; identities core5; state only
 `empty|removed`, with actual non-child pidfd/generation proof held separately.
11. `physical_parent_identity` core5 of unchanged original helper parent.
12. `partial_record` exact `{sequence,ledger_sha256,body_sha256,size,identity,names}`.
 Sequence1; first digest is existing ledger-domain digest; body digest is raw
 complete canonical event SHA; size1..16384; identity6 with Root0400/nlink2;
 names exactly `["00000001.json","00000001.json.pending"]` in that order.
13. `original_pin` pin whose creator is original_process.pid.
14. `inherited_recovery_pin` pin whose creator is failed_process.pid.
15. `transition_lock` pin whose creator is transition_process.pid.
16. `old_broker` exact `{identity,disposition,before_frozen,after_frozen,hold_source_sha256}`.
 Core5; before_frozen exact1; disposition `restored-zero|retained-one`;
 after_frozen exact0 or1 matching disposition. Facts never authorize a write.
17. `mount` unchanged exact retained bound mount.
18. `views` stable full-table digests.
19. `fd_census` exact `{failed_sha256,original_sha256}`.
20. `counters` with ledger_events_used1/helper use0/max32/max2.

Its digest is SHA256 of
`hfcache-fixture-initial-capture-transition-v1\0` followed by its exact canonical
bytes. Decoder only returns frozen inert body/digest/projection data.

`initial-capture-recaptured.json` exact keys:

1. `schema_version` exact integer1.
2. `kind` exact `operator-fixture-initial-capture-recaptured`.
3. `recovery_id`, unchanged.
4. `approval_sha256`, unchanged.
5. `old_scope`, unchanged.
6. `transition_sha256`, the first sidecar's typed domain digest.
7. `process`, equal to the actual transition supervisor process.
8. `source`, the freshly qualified physical-capture source profile.
9. `old_head` exact `{sequence,ledger_sha256}` with sequence1/first domain head.
10. `new_head` exact `{sequence,ledger_sha256,body_sha256,inventory_sha256}`;
 sequence2, strict existing captured record domain/raw digests, current census.
11. `original_pin`, same exact original identity/creator.
12. `recovery_pin`, newly opened OFD whose creator is process.pid.
13. `transition_lock`, same retained independent identity/creator.
14. `mount`, same bound mount.
15. `views`, fresh stable complete table digests.
16. `counters`, ledger_events_used2/helper use0/max32/max2.

Its digest is SHA256 of
`hfcache-fixture-initial-capture-recaptured-v1\0` plus exact canonical bytes.
The pure codec requires closed shapes, bounded strings, exact int/enum/hash
grammar, internal process/creator/counter equalities and canonical roundtrip.
Cross-record/body/actual-handle joins are mandatory in the native owner, not
implemented by parsing. The inert [transition golden](../tests/fixtures/schemas/private/initial-capture-transition.json)
and [recaptured golden](../tests/fixtures/schemas/private/initial-capture-recaptured.json)
match the [codec](../src/hfcache/storage_provider_fixture_initial_transition.py)
and its [grammar tests](../tests/unit/test_storage_provider_fixture_initial_transition.py).
These data checks supply no native qualification.

Phases are captured, abandoned-removed, reserved, prepared, dispatching,
returned, fenced, bound, absent, old-stop-requested, old-fenced and
release-authorized. Captured records bind the stable old FD census digest;
abandoned-removed binds its exact old directory identity; reserved binds the
new native execution scope. Prepared/dispatching facts include scope, complete
prepared frame as lowercase hex and its digest, actual helper PID/birth,
cohort/parent identities, program and launch digests. Returned substitutes the
complete outcome frame/digest. Fenced records retain those native identities,
actual returncode, both true output EOFs and nullable actual prepared/outcome
frames; missing output is never fabricated. Frame decoding must match exact
scope/launch and recorded digests.

Bound facts contain scope and full live mount-table digest. Absent facts add
the known original mount ID/device and stable old census digest. The absence
golden is an absent ledger record, never a live absence constructor.
Old-stop-requested names only the original PID/birth. Old-fenced adds exact
parent/broker identities, each observed empty/removed generation state and the
absence-record digest. The controller-fence golden is this ledger phase,
never a Popen join or native stopped capability. Release-authorized binds
absence and old-fence record digests before finite known descriptor closure,
with both pins last. Its golden is permission history, never evidence that
every close succeeded. Actual owner tokens remain distinct from all records.

One native owner retains the full immutable ledger/input history. Any other
recovery-ID directory, nonempty current ledger/inputs or unresolved prior owner
refuses fresh capture. A new process, wrapper or ID cannot reset the remaining
cleanup count. Local-only kernel qualification outside the old scope grants
no recovery authority and consumes no old cleanup number. Actual prepared
EOF/fence qualification consumes number2; only the same actual owner with a
fresh bound proof may reserve the final number3. Known business refusal and
unknown descriptor ownership remain distinct; physical uncertainty forbids
fresh proc opens and numeric-slot repair or close retries.

The inert factories in `tests/fixtures/examples.py` generate the private
[approval](../tests/fixtures/schemas/private/operator-fixture-recovery-approval.json),
[program](../tests/fixtures/schemas/private/storage-provider-fixture-recovery-program.json),
[launch](../tests/fixtures/schemas/private/storage-provider-fixture-recovery-launch.json),
[prepared](../tests/fixtures/schemas/private/storage-provider-fixture-recovery-prepared.json)
and [outcome](../tests/fixtures/schemas/private/storage-provider-fixture-recovery-outcome.json)
goldens. The ledger examples are
[dispatch](../tests/fixtures/schemas/private/operator-fixture-recovery-event.json),
[absence](../tests/fixtures/schemas/private/operator-fixture-recovery-absence.json),
[old-controller fence](../tests/fixtures/schemas/private/operator-fixture-recovery-controller-fence.json)
and [release authorization](../tests/fixtures/schemas/private/operator-fixture-recovery-release.json).
They are data-only examples; parsing them never creates native ownership.

The private fixture helper
[prepared-address](../tests/fixtures/schemas/private/storage-provider-fixture-helper-prepared-address.json)
and [outcome](../tests/fixtures/schemas/private/storage-provider-fixture-helper-outcome.json)
frames have integer `schema_version=1`, distinct closed `kind` values and exact
shared fields `plan_id`, `plan_sha256`, `attempt_id`, `admission_sha256`,
`launch_sha256`, `binding_index` and `phase`. The phase is exactly `mount-export`,
`mount-archive`, `unmount-export` or `unmount-archive`; index is integer0or1.
Each canonical ASCII JSON body has sorted keys, two-space indentation and one
final newline, prefixed by a four-byte network-order length. Body/frame bounds
are2048/2052bytes. Extra/trailing/noncanonical frames, duplicate keys and scalar
coercions refuse. Neither parser authenticates its sender or performs I/O.

Prepared-address kind `operator-fixture-helper-prepared-address` adds exactly
`prepared_ipv4`, a nonzero canonical IPv4 claim. The actual parent authenticates
its scoped child/program, verifies address approval and durably records that
exact preparation before releasing an effect gate. Unmount uses the retained
qualified endpoint, never new DNS. A readiness byte alone supplies no address.
Outcome kind `operator-fixture-helper-outcome` adds exactly `status`, `errno`
and `mounted_root_fd`. Status is `returned-ok`, `returned-error` or `unknown`;
only returned-error has positive errno1–4095. The FD is null or integer3–1048575;
nonnull is legal only for a successful mount. Successful return with a null FD
preserves syscall success while mounted-resource custody remains unavailable.
These frames have separate domain digests; data, raw success and copied proc
metadata cannot construct a live resource owner, Ready, stop or transfer proof.
Ordinary helperlaunch1 and its readiness grammar are unchanged.

The distinct private [fixture launch document](../tests/fixtures/schemas/private/storage-provider-fixture-launch.json)
has integer `schema_version=1`
and exactly `kind=operator-fixture-helper-launch`, `phase`, `admission_json`,
`plan_fd`, `plan_sha256`, `program_fd`, `program_sha256`, `stage_fd`, `pin_fd`,
`donor`, `target`, `cgroup` and `helpers`. Canonical compact sorted JSON ends
with one newline, has no length prefix and is bounded256KiB. `admission_json`
preserves the complete unchanged canonical admission envelope, without adding
a newline or recreating its body. Plan/profile digests and donor PID/birth/lock
slot must match it. Donor has exactly `pid`, `start_ticks`, `pidfd`, `lock_fd`.
Helpers are the fourteen fixed names, each exactly `fd` and `sha256`.

Target has exactly `fd` and `facts`. Its closed facts bind actual plan/admission/
attempt/index, derived mountpoint/managed base, local ancestry/target descriptor
facts and full target metadata, host/executor local mount records, geometry
digest and process-root identity. Directory `name` preserves the actual basename
(root `/`, then each derived path component). It is not a second supplied host
locator. All descriptor roles are distinct. The stage's numeric-only arguments
are launch/stage/attachment/effect/ready/result/ack FDs; attachment/effect/ack are
read-only Root FIFOs and ready/result are write-only Root FIFOs. Five control
channels are distinct from all inherited sources, donor pidfd, pin and underlay.
Data roles alone prove neither actual descriptor ownership nor program authority.

Host UID-map/root/namespace checks and actual Root-local plan/profile/stage/
helper capture precede helper compilation. Capture includes the plan/profile in
the minimum of8MiB and the plan custody limit, with remaining-byte checks before
each subsequent read. Local target mount identities precede directory getattr.
Launch1 entry supports mount-export only. Launch2 adds the separately guarded
unmount-export entry described below; archive phases remain inert until their
actual creation/drain/resource prerequisites are implemented. An accepted codec
phase never authorizes its execution.

After actual preparation, one scoped prepared-address frame precedes exact R.
Effect requires exact H followed by EOF on the exclusive parent writer; no
alternate or trailing bytes are accepted. The stage marks irreversible ownership
before the single syscall invocation. A successful mount reports raw success
and its held O_PATH candidate; the parent must acquire and durably record actual
root and original-pin custody before exact A followed by EOF. Post-effect EOF,
nonexact acknowledgement, donor death or failure enters a low-CPU retained hold
with no new opens, effects or retries until actual owned kill/recovery. Pre-effect
EOF is abort, never proof of process stop. Closed F+phase diagnostics cannot
become readiness or echo source/path/native text. Mounted-root absence, actual
executor stop and ordinary unmount remain separate concrete qualifications.
Its canonical factory is `storage_provider_fixture_launch()` in
`tests/fixtures/examples.py`; the fixture is inert data and proves no mount.

Fixture launch2 preserves launch1 and adds required nullable `unmount` to the
same fourteen fields. Version2 mount-export requires null. Version2
unmount-export requires exactly `scope`, `capture_sha256`, `prepared_ipv4`,
`mount`, `root` and `execution_id`. Scope is the original authenticated mount
scope; capture digest is the committed original capture record. Mount is the
exact retained NFS4 mount row, and root is its original parent O_PATH fdinfo
(`flags`, `mount_id`, `inode`) after actual root-FD closure. Those copied facts
do not claim a fresh root getattr or construct drained custody. Endpoint is
the original canonical nonzero IPv4, never new DNS. Execution ID is fresh
32-character lowercase hex allocated by an actual private cleanup claim.

The exact derived unmount cohort is
`fixture-<admission-attempt>-unmount-export-<execution_id>` and immutable launch
name is `<admission-attempt>.unmount-export.<execution_id>.launch`. Actual
`FixtureCleanupClaim` custody requires the prior real helper fence/output EOF,
drained resource/original pin, fresh exact local mount metadata and current
approved plan/program. It is consumed once by unmount preparation. A parsed ID
or projection grants none of those rights. One monotonic resource/executor
ledger caps initial plus two cleanup helpers, also bounded by plan attempts and
journal steps; wrapper reopen never resets it. Frozen admission, destination
and binding remain unchanged; a nonce does not authorize replay.

Unmount validates retained local underlay and protected ancestors, stopping
before the covered leaf; live host/executor mount records must exactly match
the retained mount without descendants, replacements or stacking. It performs
no NFS getattr/leaf open/listing or DNS and uses only the derived protected real
path with UMOUNT_NOFOLLOW8. Force, lazy, expire and proc-FD unmount are forbidden.
The actual typed drained authority remains parent-only. Changed/poisoned source
or plan denies new preparation/H while existing resource/pin and retained
metadata kill/fence remain owned; no healthy-wrapper or cached-byte override.

After the single unmount syscall, raw outcome always enters retained HOLD;
unmount does not reuse the mount's capture-A meaning. The parent explicitly
requests actual kill, proves real fence/output EOF, then independently observes
and durably records exact absence under the original pin before releasing it.
Neither syscall return, timeout, killed process, fence nor `absent` JSON alone
constructs absence. A failed/unknown unmount keeps ownership. Another bounded
cleanup requires a fresh actual claim after prior fencing and fresh retained
mount proof, never a same-name retry or fabricated success.

The inert [launch2 unmount golden](../tests/fixtures/schemas/private/storage-provider-fixture-launch-unmount.json)
is constructed by `storage_provider_fixture_launch_unmount()` in
`tests/fixtures/examples.py`. It proves neither a real cleanup claim nor mount
absence; the original launch1 golden and factory retain their exact bytes.

The private [fixture mounted-capture record](../tests/fixtures/schemas/private/storage-provider-fixture-mounted-capture.json)
has integer `schema_version=1`,
`kind=operator-fixture-mounted-capture` and exactly `scope`, `prepared_sha256`,
`prepared_ipv4`, `outcome_sha256`, `process`, `root_descriptor`, `parent_fdinfo`,
`child_fdinfo`, `mount`, `host_mountinfo_sha256` and `parent_mountinfo_sha256`.
Scope is the original seven-field mount scope; process is exactly `pid` and
`start_ticks`. Each fdinfo has exactly `flags`, `mount_id`, `inode`; parent flags
are O_PATH|O_DIRECTORY|O_CLOEXEC, child flags additionally include O_NOFOLLOW.
Both identify the same actual NFS mount/inode. Mount is the complete exact
NFS4 mount row. Canonical sorted indent2 ASCII JSON ends with one newline and
is bounded8192bytes. Its digest is SHA256 of
`hfcache-fixture-resource-capture-v1\0` followed by those exact bytes. Descriptor
numbers and copied records are history, never actual resource constructors.
Its canonical factory is `storage_provider_fixture_mounted_capture()` in
`tests/fixtures/examples.py`.

Post-effect [reconciliation](../tests/fixtures/schemas/private/storage-provider-fixture-resource-reconciliation.json)
has a separate private record with integer
`schema_version=1`, `kind=operator-fixture-resource-reconciliation` and exactly
`scope`, `prepared_sha256`, `prepared_ipv4`, `outcome`, `process`, `cohort`,
`state`, `underlay`, `mount`, `host_mountinfo_sha256`, `parent_mountinfo_sha256`.
Scope is the original seven-field mount-export scope. Process is exactly `pid`
and `start_ticks`; cohort is the original actual helper path. Underlay is the
original local descriptor's `flags`, `mount_id`, `inode`, never an NFS root.
State is `absent` with null mount or `bound` with the complete exact NFS4 mount
row. Outcome is null when no complete authenticated original result exists;
otherwise it is exactly `status`, `errno`, `mounted_root_fd`, `sha256`, preserving
the original raw values and scoped outcome digest. Missing output must never
be fabricated as an unknown-result frame. Preparation retains its original
authenticated endpoint/frame digest. Canonical sorted indent2 ASCII JSON plus
newline is bounded8192bytes; its domain is
`hfcache-fixture-resource-reconciliation-v1\0`. No captured-root inode or capture
digest is invented. These bytes reconstruct no live owner or stopped authority.
Its canonical factory is `storage_provider_fixture_resource_reconciliation()`
in `tests/fixtures/examples.py`.

Actual reconciliation requires the original accepted dispatch, real associated
helper fence, joined process, both output EOFs, final known SDK closure and
retained original pin/underlay. All known owned NFS references close before the
observation; uncertain source, descriptor, close or surviving executor retains
ownership and refuses fresh proc opens. Complete host/self local mount tables
must agree before and after local pin/underlay checks. Bound observations retain
the exact approved source/root/options/endpoint and reject changed lineage,
descendants, stacks and aliases. Absence independently proves any known original
mount ID gone everywhere and no replacement or overlapping mount, without
covered-leaf traversal or NFS getattr. Durable publication precedes either the
constructor-only reconciled-mount ticket or finite known absent-owner retirement.
Publication, syscall return or a parsed absent record alone grants neither.

The private fixture [drain record](../tests/fixtures/schemas/private/storage-provider-fixture-resource-drain.json)
has integer `schema_version=1`,
`kind=operator-fixture-resource-drain` and exactly `scope`, `capture_sha256`,
`process`, `cohort`, `root`, `underlay`. Scope is the original seven-field mount
scope, process is exactly `pid`, `start_ticks`, and cohort is the original actual
helper path. Root preserves the captured parent fdinfo (`flags`, `mount_id`,
`inode`) after actual NFS-root closure; underlay records those same three fields
for the retained original local descriptor. The capture digest names the actual
committed capture record. Canonical sorted indent2 ASCII JSON plus newline is
bounded8192bytes; its digest domain is `hfcache-fixture-resource-drain-v1\0`.
The actual associated helper fence, both output EOFs and known owned-reference
closure precede publication. Durable publication precedes a cleanup-eligible
drained ticket; copied root facts never establish a live root or drain authority.
Its canonical factory is `storage_provider_fixture_resource_drain()` in
`tests/fixtures/examples.py`.

The separate terminal [cleanup-absence record](../tests/fixtures/schemas/private/storage-provider-fixture-resource-absence.json)
has integer `schema_version=1`,
`kind=operator-fixture-resource-absence` and exactly `scope`, `custody_kind`,
`custody_sha256`, `cleanup_scope`, `execution_id`, `prepared_ipv4`, `outcome`,
`process`, `cohort`, `underlay`, `host_mountinfo_sha256`,
`parent_mountinfo_sha256`. Original scope is the seven-field mount-export scope;
cleanup scope is seven-field unmount-export with the same frozen plan, attempt,
admission and binding, plus the actual cleanup launch digest. Execution ID is
the actual claim's lowercase32hex nonce. Custody kind is `captured` with the
actual capture digest or `reconciled-mount` with the bound reconciliation digest.
Process/cohort name the actual cleanup helper, not the original mount helper.
Endpoint is the original authenticated IPv4; underlay is the retained local
fdinfo. Required nullable outcome is null when no complete authenticated cleanup
result exists; otherwise it is exactly `status`, `errno`, `mounted_root_fd=null`,
`sha256` and preserves the actual scoped result. Canonical sorted indent2 ASCII
JSON plus newline is bounded8192bytes; its domain is
`hfcache-fixture-resource-absence-v1\0`.
Its canonical factory is `storage_provider_fixture_resource_absence()` in
`tests/fixtures/examples.py`.

Only the exact actual cleanup execution and matching real joined/empty/removed
fence, both output EOFs and known descriptor closure permit terminal absence
observation. Stable complete host/self tables, original local geometry and
pin/underlay checks must prove all known mount IDs gone everywhere, with no
replacement, descendant, stack or alias. Known IDs/verified rows from a partial
capture remain retained before root-FD closure even if capture never completed.
No NFS leaf traversal/getattr is permitted. Durable terminal publication precedes
finite once-only pin retirement; failed publication or uncertain close remains
owned. Record bytes and apparently successful unmount cannot grant completion.
If the same actual cleanup guard instead observes the unchanged exact bound
mount, absence observation returns no absence capability and preserves healthy
retained pin/ticket custody. Normal guard postchecks still run; no absence record
is published or pin retired. A new cleanup still requires a fresh bounded actual
claim. Changed, moved, aliased or uncertain observations remain held/refused.

Launch3 preserves launch1/2 byte grammar and is operational only for
unmount-export. Its required `unmount` has exactly `scope`,
`resource_kind=reconciled-mount`, `custody_sha256`, `prepared_ipv4`, `mount`,
`root=null`, `execution_id`. Custody digest names the actual committed bound
reconciliation record; scope remains the original mount scope. The exact actual
ticket type chooses this version inside the SDK, with no caller version/kind
selector. Original underlay, one-use cleanup claim, current source, derived
cohort/name, ordinary NOFOLLOW syscall, retained HOLD and independent post-fence
absence requirements are unchanged. Captured and reconciled tickets share the
same monotonic three-helper ledger; conversion does not replenish it.
Its inert [launch3 golden](../tests/fixtures/schemas/private/storage-provider-fixture-launch-reconciled.json)
is constructed by `storage_provider_fixture_launch_reconciled()` in
`tests/fixtures/examples.py`; it proves no actual reconciliation or cleanup claim.

The confined archive-worker observation has version1 for ordinary initialization
or validation. Version2 uses the same closure and adds the required
`wrong_sentinel` object only after every ordinary validation check passes.
The nested [wrong-sentinel evidence](../tests/fixtures/schemas/private/storage-provider-fixture-wrong-sentinel.json)
is its own closed version1 kind, `operator-fixture-wrong-sentinel-refusal`.
It includes the actual canonical `archive_id`, its alternate
`expected_archive_id` with the lowest UUID bit changed, equal
`sentinel_sha256_before` and `sentinel_sha256_after` tied to the positive
validation digest, `refusal_code=HFMNT007`, and the four ordered
`skipped_writable_checks`. No positive result, mount control or readiness can
be constructed from this negative record. Version1 remains readable and
supplies no wrong-sentinel evidence. Version2 is bounded by the original
4096-byte observation limit.

Before H, reserve four8192byte resource roles: capture, one reconciliation,
drain and terminal absence. Capture may already exist after a failed ACK.
Per-helper inputs/outcomes and three cleanup identities must also fit the
existing reserved source/journal/file budgets. No post-effect limit increase,
unbounded observation record or replacement-name replay is permitted.

Each actual fixture [helper fence](../tests/fixtures/schemas/private/storage-provider-fixture-helper-fence.json)
has separate bounded history: integer
`schema_version=1`, `kind=operator-fixture-helper-fence` and exactly `scope`,
`process`, `cohort`, `returncode`, `ready_eof`, `result_eof`. Scope is the exact
seven-field helper scope; process is exactly `pid`, `start_ticks`. Cohort has
exactly `path`, `identity`, `parent_identity`, where each identity preserves the
original five local cgroup fields (device, inode, mode, uid, gid). Returncode is
the actual signed32 process status. Both EOF fields require literal true.
Canonical sorted indent2 ASCII JSON plus newline is bounded2052bytes; its domain
is `hfcache-fixture-helper-fence-v1\0`. It supplies no actual stopped authority.
Its canonical factory is `storage_provider_fixture_helper_fence()` in
`tests/fixtures/examples.py`.

Publish that immutable `.fence` input only after real join/pidfd exit, original
empty cgroup removal, both output EOFs and known execution/input-FD closure.
Append its evidence digest in the once-only native FENCED journal transition
before another PLANNED step. An unknown native result remains unknown/retained;
never invent RETURNED to advance the journal. Reserve all four future fence
records (initial mount plus three bounded cleanup helpers) and their file slots
before the original H. Claim admission checks plan attempts and journal steps
before exposing the actual one-use claim, including the complete retained
logical-admission count and presence of the exact original record. It does not
reinterpret logical attempts as helper executions. Wrapper reopen, new nonces or copied
fence bytes replenish no limit or authority.

The private [identity-evidence document](../tests/fixtures/schemas/private/storage-provider-identity-evidence.json)
has integer `schema_version=1` and exactly `receipt_json`, `selection_digest`,
`epoch_digest` and `boot_id`. Sorted compact JSON ends with one newline.
`receipt_json` retains the exact canonical unframed native validation receipt.
Decoding also requires the separately retained exact native request; intent is
not duplicated. Request/spec/policy scope, expected UUID, native identity and
validation evidence, observation and domain hashes must agree. This version
represents validation results, not a new readonly inspection phase. Its UTF-8
bound is `2*MAX_REPLY_BYTES+4096`. Parsed data grants no publication capability.

The private [execution context](../tests/fixtures/schemas/private/storage-provider-execution-context.json)
has integer `schema_version=1` and exactly `controller_id`, `selection_digest`,
`epoch_digest`, `operation_id`, `owner_id`, `request_digest`, `owners` and
`inventory_digest`, with the same compact encoding and a512KiB bound. `owners`
contains1–256 sorted unique entries, each exactly `target_id`, `archive_id`,
`original`, `spec_version`, `spec_digest`, `possibly_realized` and `identity`.
The two booleans are strict facts, never authority flags. Known `identity` has
exactly canonical `endpoint`, `filesystem_id`, decimal-text unsigned64
`root_inode` and private `evidence_digest`. Null identity is allowed only for a
proved unmaterialized nonoriginal owner. The original and every possibly-realized
owner require established identity. Missing observations never imply empty
inventory. Its domain digest and validation-inventory digest remain data until
the actual SQL/controller/journal boundary is qualified. Canonical inert
factories live in `tests/fixtures/examples.py`; no public context input exists.

Private inherited payload manifests retain schema1 for validation/realization
only. Schema2 adds exactly `phase` and required nullable `creation` to the same
message/policy/inventory/donor/lock fields. Its phases are `initialize-parent`,
`initialize-archive` and `initialize-validate`; all retain the exact confirmed
initialize request and digest. Parent creation requires `creation: null`. Later
phases require exactly `evidence_json` and `digest`, binding the canonical existing
schema1 created-child evidence and its `hfcache-storage-created-child-v1` digest.
This serialized context is inert: only a Root producer with live creator/control
custody can issue the final-phase input. Legacy schema1 cannot authorize initialize
or accept a phase override. The separate launch document stays schema2.

The existing initialization evidence remains the exact six-key canonical object
`phase`, `request_digest`, `creation_digest`, `creation`, `identity` and
`created_directories`, without a new outer schema field. Its
`hfcache-storage-initialization-v1` digest, created-child bytes, physical identity,
source/root/options and fresh-layout directory set are checked by the stdlib
[evidence codec](../src/hfcache/storage_provider_creation.py). These bytes contain
neither an observed mountpoint nor filesystem type and cannot prove those facts;
actual phase execution and fresh final validation supply their separate proofs.
Parsed or bound evidence grants no process, mount, initialization or Ready custody.

The private execution-intake2 envelope preserves existing message1, context1 and
reply1 bytes. It has exactly integer `schema_version: 2`, `message_json` and
`context_json`. The two values are UTF-8 text containing the exact canonical
unframed message1 and context1 documents; only execute/request and matching
controller/selection/epoch/operation/owner/request/spec scope are valid. Its
canonical outer bytes use sorted compact JSON and one final newline, preceded
by a four-byte network-order payload length. The limit is
`2*(2097152+524288)+4096 = 5246976` payload bytes. A flat lexical scan admits
only the two bounded string tokens and fixed version before JSON allocation;
unknown/duplicate keys, nesting, malformed strings, extra bytes or noncanonical
inner/outer representations refuse. The digest domain is
`hfcache-storage-provider-execution-intake-v2\0`. The canonical factory is
`storage_provider_execution_intake()` in `tests/fixtures/examples.py`.

These bytes grant no authenticated peer, complete physical inventory, Root
journal admission, effect, stopped custody, Ready or SQL outcome. Actual sole-SQL
peer/artifact/epoch qualification, retained native process/pin ownership and
durable context binding remain separate requirements. An observation receipt or
fresh wrapper cannot replace them. Existing message1 observe/drain and reply1
remain compatible. The protected provider requires these live qualifications
in addition to the schema15 metadata and parsed intake.

### Provider context sidecar and sealed input

The [private context sidecar](../tests/fixtures/schemas/private/storage-provider-context-sidecar.json)
is stored as `<operation_id>.context.json` beside its immutable admission. It
uses canonical compact sorted UTF-8 JSON with no trailing newline. The envelope
has exactly `body` and `sha256`, the latter hashing the canonical body. The body
has nine keys:

- `schema_version` is integer `1`, and `kind` is `storage-provider-context-sidecar`.
- `admission_digest` is the original admission body SHA-256.
- `intake_digest` is the execution-intake2 domain digest.
- `context_digest` is the execution-context1 domain digest, and `context_json`
  holds the exact canonical context text including its final newline.
- `peer_json` holds the closed 17-key canonical peer binding, bounded to 16 KiB.
  `peer_digest` hashes its exact UTF-8 bytes with the
  `hfcache-storage-provider-received-peer-v1\0` domain.
- `receiver` contains exactly `process_id`, `process_start`, `boot_id`,
  `selection_digest` and `epoch_digest`. The epoch digest hashes the exact
  selected-epoch bytes.

The sidecar limit is `2*(512 KiB + 16 KiB) + 16 KiB`. The decoder checks the
admission, receiver, peer, and complete request/context scope. It reconstructs
the canonical intake from the original admission message and recorded context to
verify its digest. Sidecar history records evidence of admission. Reconnecting
native ownership requires actual retained handles. The journal publishes the
sidecar first and preserves an incomplete pair for reconciliation. Existing
admission and event encodings are unchanged.

The [private context manifest](../tests/fixtures/schemas/private/storage-provider-context-manifest.json)
has exactly nine keys: `schema_version` (integer `3`), `intake_json`,
`validation_policy`, `validation_policy_digest`, `parent`, `child`, `lock`,
`phase` and `creation`. The native manifest encoding uses sorted, indented
UTF-8 JSON with one final newline and a 4 MiB limit. The intake string retains
the exact canonical execution-intake2 payload, including its final newline,
without the four-byte frame header. The intake supplies the request and the
complete inventory. Schema3 has no separate message or inventory fields.
An ordinary managed realization or revalidation of its retained mount adds
`mounted_id`, a positive integer that binds the root already owned by the
current parent to the confined validate phase. For revalidation, the frozen
inventory must contain the identified, previously realized managed target. The stage allows a writable target rule only when the approved binding's
current native mount ID matches. The unprivileged worker checks the current
host and execution views at every inherited validation guard. The existing
adopted and initialization forms keep their exact field sets.

An optional native payload program schema 3 retains the context program's
seven captured sources and adds `original_first_mkdir` with `archive_id`
and `sentinel_sha256`. Its selected default validation manifest adds those
two fields and `approval_sha256` under `original_first_mkdir`. The protected
launcher rechecks all three values against the original program capture.
The scoped worker may emit private `storage-provider-first-mkdir-refusal`
schema 1, bounded to 2 KiB, for a single reserved `mkdirat` returning
`EROFS`. The receipt binds request, context, approval, retained filesystem
and sentinel, mount and directory identities, reserved leaf, mode 0700 and
kernel-confirmed absence on either side of that syscall. The existing
ordinary stopped report and acknowledgement carry the observation. Its SQL
result retains the unavailable observation with a null archive ID. The linked
private examples preserve the [program](../tests/fixtures/schemas/private/storage-provider-original-probe-program.json),
[manifest](../tests/fixtures/schemas/private/storage-provider-original-probe-manifest.json)
and [refusal](../tests/fixtures/schemas/private/storage-provider-first-mkdir-refusal.json).

Private `selected-original-acquisition.json` schema 4 identifies an
independently installed test fixture. It binds the native bootstrap, active
plan, selected policy and original archive UUID to three records. `package`
identifies the generated directory, package name and digest, UUID, sentinel
digest and numeric ownership. `installation` records the NAS administrator's
verification of that package, the exact direct client source and the NAS-local
directory inode. `control_volume` contains the captured client mount and the
matching NFSv4 volume row. The receiving client compares its own root inode
and both filesystem-ID components again during acquisition. The schema 3
validation program still binds the UUID and sentinel digest. See the [private
example](../tests/fixtures/schemas/private/portable-original-acquisition.json)
and [operator procedure](storage-provider.md#prepare-an-empty-read-only-test-export).

The scoped ordinary stopped report preserves the existing stopped-outcome1
fields and adds `ordinary`. It holds the exact possible-effect
`dispatch_digest`, positive integer `mount_id` and `helper` with process PID,
start ticks and exact same-operation `helper-…-mount-archive` cgroup under
the protected provider service. The payload process must be distinct. The
ordinary dispatch event must be the one immediately preceding the stopped
payload event recorded by the acknowledgement. The adopted stopped report
form has no `ordinary` member. Reports and acknowledgement files preserve
facts. Live release and closure still require their actual owners.

The private [golden report](../tests/fixtures/schemas/private/storage-provider-failed-realization-stopped.json)
illustrates the journal's captured first-realization failure history
with kind `storage-provider-failed-realization-stopped-outcome` and version 1.
The exact keys are `schema_version`, `kind`, `validation_json`, `cleanup`,
`journal_sequence`, `journal_event_digest` and `receipt_json`.
`validation_json` is the canonical ordinary stopped report for the original
validator observation. The observed status is unavailable. Its original
validation evidence must match the frozen policy and complete inventory,
contain only `HFMNT007`, and record no identity, revalidation, checks or
entry into writable probes. The worker supplies no outer error or message.
Its selected context must retain this same target with
no known identity or earlier unresolved effect. The terminal observed receipt retains the original observation bytes,
including timestamp and evidence digest, with separate cleanup evidence.

`cleanup` contains `mount_launch_digest`, `retained_digest`,
`dispatch_digest`, `program_digest`, `launch_digest`,
`underlay_geometry_digest`, `return_digest`, `fence_digest` and `helper`.
The helper has the existing PID and start-tick fields and the exact
`helper-…-unmount-failed-realization` cgroup. The mount helper, validation
worker and cleanup helper must have distinct process identities within
one provider service unit. Each differs from the retained journal receiver.

The verifier requires the consecutive mount dispatch, validator observation,
cleanup retention, cleanup dispatch and terminal absence events. The original
dispatch reserves six remaining slots for its five native receipts and final
ACK and the per-file byte budget for the frozen validation evidence. The
report embeds that evidence through three JSON strings, and packing the
journal ACK adds a fourth. The protected append verifies the resulting
maximum sizes before publishing the dispatch, while the original mount
gate is still closed. The dispatch includes its exact admission and launch digests and a
`cleanup_program_digest` matching the later retained program. Cleanup
retention joins the admission, selected context, mount dispatch, validator
event, complete original stopped-report digest, captured mount ID, underlay and program. Cleanup dispatch joins the
same admission, retention, mount ID, program, launch and helper. The terminal
evidence uses `ordinary-failed-realization-absence` and joins the same mount
ID, validator, retention and dispatch with an exact `returned-ok` projection
and return and fence digests. A preceding accepted envelope can carry only
inert history. Schema16 stores the compound stopped report with the original
failed result in `storage_provider_realization_absences`. Its columns bind the operation,
owner, request and execution-context digests, the compound-report digest,
the validator and absence event digests, and the complete canonical report.
The schema15 predecessor cannot acknowledge a compound result. The v1 ACK
envelope binds the complete compound report using the separate domain
`hfcache-storage-provider-failed-realization-stopped-outcome-v1\0`.
Only a stopped report observed on the authenticated broker session qualifies
for SQL publication. The selected writer reads back the result and complete
absence row before returning its acknowledgement on that session. The native
broker verifies the acknowledgement against its retained journal evidence.

For successful selected native initialization, stopped-outcome2 retains the same
kind, scope, normalized timestamps, digest domain and ACK. Its only additional
field, `initialization`, carries the canonical `created_json` and
`initialized_json` and the `creator` and `initializer` process records.
Each process record contains its original `pid`, `start_ticks` and `cgroup`.
The top-level payload identifies the third, separately stopped
`initialize-validate` process. The three cohorts must belong to this operation
and the same native provider unit. Journal readback binds that unit to the
original admitted API peer's cgroup, including its exact independently enrolled
named-service suffix where present. Both documents must bind to the same confirmed
request. The completed validation must pass against the same created inode,
sentinel, mounts and frozen inventory. This successful form publishes the complete observed Ready result. Its durable
journal must contain both events for the control mount, the creator result,
both events for control release and installation of the created archive, the
initializer result and final validation in that order. Each physical return
records the full NFSv4 filesystem ID and the independently measured legacy
VFS ID from the same held mount, using null for a kernel-reported zero VFS ID.
The payload must match the representation selected by its frozen inventory.

The closed pre-mkdir refusal uses the same stopped-outcome2 envelope, with
`payload` identifying the fenced `initialize-parent` creator and
`initialization_refusal` replacing `initialization`. It carries the exact
`creator_receipt_json`, `creator_event_digest`, `control_mount_id`,
`mount_dispatch_digest`, `mount_return_digest`, `unmount_dispatch_digest`,
`unmount_return_digest` and the `unmount_helper` PID, start ticks and cgroup.
The creator's separate raw HFMNT014 result records its two pre-mkdir,
no-follow observations. Its durable wrapper stays running until ordinary
control release. The protected journal must contain both original control
helper dispatch/return pairs, that running wrapper between them and the
distinct final refusal after release. Both control returns identify the
same host mount ID, complete NFSv4 filesystem ID and root inode as the creator.
The final HFMNT014 operation is failed with unavailable health. It does not
publish an archive identity. Other partial or uncertain outcomes keep custody. SQL schema18 retains this
typed refusal in the same eight-column first-operation absence table as the
historical failed-realization report. For initialization its predecessor
column holds the retained creator event digest and its absence column holds
the terminal event digest. Both formats strictly bind to the immutable
request, committed context, matching failed result and unavailable observation.
A generic public failure or error string has no inventory authority.

Schema19 retains the prior eighteen migration checksums. A legacy
`job_specifications` row keeps schema1, namespace `jobs-v1`, its exact JSON
and intent digest. A negotiated row uses schema2 and namespace `jobs-v2`.
Its top-level `target_id`, `archive_id`, `storage_spec_version` and
`storage_snapshot_digest` agree with its sealed `job_storage_scopes`
row. For Sync and Plan, each selected Library version points to that target.
For Verify, the immutable request includes the target ID, a revision selector
with a commit SHA and a publication ID. A retry retains the parent's exact
storage specification and narrows the work to the proven failed items with their
original version and SHA pins.

The negotiated private worker lease retains the controller's original archive
binding and signs the job's target, archive UUID, spec version and digest.
The worker receives the selected bound spec and the retained physical owner
inventory. Attempt rows use the admitted target and archive UUID. Historical
results reproduce their configuration fingerprint from the immutable spec
and recorded provider policy. Archive sentinel, reference, manifest and
publication formats keep their existing versions.

For ordinary managed unmount the stopped-outcome1 envelope uses `unmount`
in place of `payload`. It holds exactly `mount_id`, `realization_operation_id`,
`realization_ack_digest`, `drain_digest`, `dispatch_digest`, `launch_digest`
and `helper`. The helper supplies its PID, start ticks and exact same-operation
`helper-…-unmount-archive` cgroup under the protected provider service.
The last three native events bind the exact accepted drain, possible dispatch
with that same helper identity, and terminal absence. The public
`unmounted` projection carries the digest of the canonical private absence
evidence under the domain `hfcache-storage-unmount-absence-v1\0`. The projected
archive UUID is null. The existing SQL result and ACK digests cover the
unmounted result without extending or rewriting physical identity history.

The private read-only completion query uses the same four-byte length framing.
Its sole member `completion_ack_json` holds the exact canonical stopped ACK
body. It uses the ACK's existing observation scope and authenticates the same
peer. An observed completion has canonical `kind` equal to
`storage-provider-stopped-completion` and the exact `ack_digest` in its reply
evidence. Root supplies it only after comparing the durable journal ACK and
stopped report with the live completed operation. Running or uncertain replies
keep the selected driver occupied. This query does not accept an ACK or
authorize another operation on its own.

The private native readiness query uses the existing `observe` envelope and
the reserved all-zero operation identifier. The owner identifier carries one
fresh nonce. The request digest binds the exact owner-registration bytes and
the approved policy version and digest. A current receiving actor returns an
observed `storage-provider-native-receiver-ready` evidence kind. The authenticated
reply echoes the nonce and scope. This observation grants no operation, effect,
archive readiness or mounted identity.

The policy is the exact `{version, policy}` from the request with the existing
validation-policy digest. The parent, child and lock preserve the existing
sealed PID/birth/boot/namespace, UID/GID and original-lock identity fields.
The `validate` phase accepts validate or realize intent with null `creation`.
The three initialization phases retain the same initialize intent and the
schema2 creation rules. The child compares the complete intake and verifies
the actual inherited manifest, parent pidfd and original flock before storage
I/O. Schema1/2 input and the separate launch format retain their prior encoding.
The normal Root producer remains held until it can qualify the SQL issuer and
original identity checkpoint.

The [protected program2 example](../tests/fixtures/schemas/private/storage-provider-context-program.json)
and [private launch3 example](../tests/fixtures/schemas/private/storage-provider-context-launch.json)
retain the fields and canonical encoding of program1 and launch2 respectively.
Their seven exact helper names, in capture order, are
`storage_provider_protocol`, `storage_mounts`, `storage_provider_sandbox`,
`storage_provider_inventory_codec`, `storage_provider_intake`,
`storage_provider_creation` and `storage_provider_context_manifest`.
Preserve the protected path/digest and inherited descriptor/digest formats.
Every source is at most 2 MiB, and the stage plus seven sources total at most
8 MiB. The program and launch limits remain 256 KiB and 16 KiB. Program2 and
launch3 take only normal manifest3. Program1 and launch2 take only manifest1/2.
The fixed stage compares the exact child principal and frozen binding before
deriving sandbox permissions.

### Selected SQL owner registration

The [private owner registration](../tests/fixtures/schemas/private/storage-provider-owner-registration.json)
is one Unix sequenced packet with a 512-byte limit. Use sorted compact UTF-8
JSON with one final newline. The six fields are integer `schema_version: 1`,
`kind: storage-provider-owner-registration`, `controller_id`, `selection_digest`,
`epoch_digest` and `boot_id`. The selection and epoch are SHA-256 digests of the
canonical selected identity and the exact selected marker bytes, respectively.

Require exact kernel sender credentials and one ancillary rights record with
exactly two close-on-exec descriptors. The first is the original API startup
flock. The second is the original SQLite owner flock. Compare each open file
description to the fixed named local inode and the live issuer's exclusive
FLOCK on that description. The SQL owner inode must also match the selected
marker. Registration carries no host paths, credential data, provider request or
effect authority. The ordinary execution and control transports reject rights.

### Original archive identity checkpoint

The [private original checkpoint](../tests/fixtures/schemas/private/storage-provider-original-checkpoint.json)
records the first read-only inspection of the adopted target. Its closed
schema has integer `schema_version: 1`, `kind: storage-provider-original-checkpoint`,
`controller_id`, `selection_digest`, `epoch_digest`, `boot_id`, `operation_id`,
`owner_id`, `request_digest`, `observed_at`, `identity` and `inspection`.
Use canonical compact sorted UTF-8 JSON with one final newline and a 16 KiB
limit. The digest domain is `hfcache-storage-provider-original-checkpoint-v1\0`.

Decode the checkpoint against the separately retained exact validation request
for `default`. The `identity` object uses the existing native identity fields,
including both mount views, expected UUID, exact NFS source, endpoint, FSID,
root inode and sentinel digest. Mount options must satisfy the request in both
views. The `inspection` object has exactly `cgroup`, `pid` and `start_ticks`.
Its cohort is the protected provider service's per-operation `original-checkpoint`
child. A live qualified provider must prove actual child stop, cohort removal
and output closure before publishing these facts. The codec grants no publication
authority and has no health, probe, result or stop fields.

Schema15 stores this initial original fact in
`storage_provider_original_checkpoints`. The original target ID is the
primary key. Its operation ID uniquely binds the exact owner, request digest,
target spec version and controller. The row retains the canonical record, its
digest, the native custody digest and physical identity fields used by the
inventory. Both the initial checkpoint and subsequent full validation must
agree on physical identity. The backup and restore graph validates both row
families and charges the checkpoint to the existing evidence reservation.

New NFSv4 observations store the server's complete filesystem ID as
`nfs4:<major>:<minor>`. Each unsigned 64-bit field uses exactly sixteen
lowercase hexadecimal digits, including leading zeroes. The provider joins
the mounted root descriptor's kernel mount ID and device to both mount views
and the NFS client's network-namespace volume table. A retained `0x…` value
continues to identify its original VFS observation. Later operations in that
inventory use the same scheme. Combining the two schemes cannot prove
disjoint roots and refuses before writable probes. The capacity domain
comes from the frozen target specification regardless of the filesystem ID.

The separate sealed input for this inspection uses schema version `1` and kind
`storage-provider-original-checkpoint-input`. Its other six keys are
`message_json`, `selection_digest`, `epoch_digest`, `parent`, `child` and `lock`.
Use the same sorted, indented encoding and 4 MiB bound as sealed validation
inputs. The message string holds the exact unframed canonical validation claim
for the original target, including the final newline. The input carries donor,
child principal, original lock and selection information in the existing field
shapes. It carries no inventory or creation data. This format is reserved for
the dedicated read-only launcher. The normal provider manifest decoder refuses
it, and a bare execute message cannot select the read-only launcher.

The inspection child returns one four-byte length-prefixed document using
canonical compact UTF-8 JSON with a final newline and a 16 KiB payload limit.
Its four fields are integer `schema_version: 1`, `input_sha256` over the exact
sealed input bytes, `observed_at` and `identity`. The supervisor binds these
bytes to the exact retained input and actual child PID, birth and cohort. It
publishes the final checkpoint only after the separate native stop and EOF
proofs. Child exit alone does not establish those proofs.

Private launch4 is reserved for the original checkpoint. It uses launch3's
closed field and seven-source set and accepts only the separate checkpoint
input. The fixed worker entry is `hfcache.storage_provider_checkpoint_worker`.
After binding verification, the target is granted read access only. Launch4
uses the dedicated read-only syscall restrictions and cannot select the normal
writable worker. It remains unavailable until the qualified Root producer is
connected to the live controller claim.
