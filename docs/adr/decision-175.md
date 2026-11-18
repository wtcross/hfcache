# Freeze approved archive subdirectories and explicit initialization permission

- Decision identity: 175.
- Status: Accepted design; provider and actual NFS qualification required.
- Date: 2026-11-16.

## Context

An approved NFS export can contain unrelated content. Mounting that export does
not authorize initializing its root or erasing existing bytes. The existing
schema1 policy and immutable target snapshots already freeze an exact protected
policy digest. Their accepted bytes and original-root provenance must remain
valid when the provider begins realizing targets.

## Decision and rationale

Keep the deterministic managed mountpoint `managed_mount_base/<target_id>`.
Protected binding policy may select a canonical relative `archive_subdirectory`
inside the approved export. Resolve the exact NFS client source as that export
plus the selected subpath, and mount it at the deterministic target mountpoint.
The archive remains a proven NFS mount root, retaining FS-02 and the existing
transactional initialization engine. Before creating a new owned child, prove
the exact parent export through a separately derived provider control mount and
no-follow ancestry; reject nested mounts and physical aliases before payload
probes. HTTP bodies cannot select a subdirectory or host path. The original
adopted target retains its exact protected bootstrap root.

Add separate protected `allow_initialization`, default false. Initialization
requires this permission, explicit confirmation of the exact target/spec/digest/
UUID and fresh inspection of a genuinely empty owned root under the common
mutation exclusion. Validate/realize never call initialization. Missing identity
never grants ownership or permits initialization of an unexplained root.

Omit both optional fields when they have their defaults. Thus existing serialized
policies and their digests remain byte-for-byte compatible. Nondefault values
are frozen by the already required policy version/digest; changing them requires
a new immutable policy version and admitted scope. Names and mutable defaults
remain outside provider authority.

The implementation keeps the original confirmed request across explicit
`initialize-parent`, `initialize-archive` and `initialize-validate` payload phases.
Only the first creates the exclusive child. Root combines its actual stopped
cohort and the exact manager control-release capability before producing the
archive-phase manifest. The child retains a live Root-sealed inherited delegation,
donor pidfd and original flock and independently refuses any parent control mount
or descendant in host/executor views. The existing sentinel-last engine runs only
against the same empty created inode. The stopped initializer and canonical
initialization evidence are then required for a distinct final semantic validation.
Intermediate receipts remain running facts and never imply Ready or SQL stop.

Existing created-child/initialization evidence bytes and domain digests remain
unchanged. Stdlib codecs validate scope without importing application code as
Root; decoded facts provide no live permission. Private manifest2 carries phase
and creation context, while legacy manifest1 remains validation-only. Unknown or
partial effects and missing manager/cgroup provenance refuse new mutation.

### Linux NFSv4 filesystem identity

The native NFS client can return zero for `fstatvfs().f_fsid` while exposing
the server's complete NFSv4 filesystem ID in the calling network namespace.
Use both 64-bit components for fresh ownership. Match the held root's device
to a unique kernel volume entry and verify the actual TCP endpoint in both
mount views. Retain a single representation throughout an existing inventory.
An unavailable legacy witness, mixed representations or a duplicate server
filesystem ID leaves physical disjointness unproved. Existing recorded bytes,
digests and job scopes retain their original meaning. See the [Linux NFS
volume table](https://github.com/torvalds/linux/blob/v6.12/fs/nfs/client.c)
and the [NFSv4.1 filesystem attributes](https://www.rfc-editor.org/rfc/rfc8881.html#section-5.8.1.9).

## Alternatives and consequences

Initializing an export root because its sentinel is missing was rejected: it
would grant effects over unrelated content. Caller-selected host paths were
rejected. Deriving mountpoints from binding names was rejected because accepted
target identities already define the deterministic domain. A separate mutable
subdirectory registry was rejected because it could retarget accepted work.

The provider must prove both mount identity and the selected archive identity.
Distinct archive subdirectories do not imply independent capacity, tenant ACLs
or cross-target hardlink support. This extension introduces no NAS provisioning
or production initialization authority.

Amends [172](decision-172.md) and [173](decision-173.md) for protected root
resolution without changing their SQL/host authority separation. Contracts:
[Storage targets](../storage-targets.md),
[configuration](../configuration.md#protected-approved-binding-policy),
[schemas](../schemas.md). Enforcement:
[policy values](../../src/hfcache/storage_models.py),
[policy tests](../../tests/unit/test_storage_policy.py).
