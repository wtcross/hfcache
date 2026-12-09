# Realize approved storage through a separate constrained provider

- Decision identity: 172.
- Status: Accepted design; actual NFS and native/rootless qualification required.
- Date: 2026-11-14.

## Context

Existing host administration deliberately has no mount authority or archive
visibility. HTTP registration cannot block on hard-mounted NFS or become a
privileged mount endpoint. A NAS-side path does not establish a client binding.

## Decision and rationale

Register desired target state in quick SQL transactions. Enqueue closed typed
requests to a separate bounded provider outside HTTP workers. Protected deployment
policy approves server/export and allowed mount options and derives deterministic
managed mountpoints. Requests cannot select shell commands, executables, host
paths, credentials or arbitrary options. Preserve existing helper policy and
native/rootless bootstrap, guard and credential boundaries.

Prove actual NFS mount/source/root, expected sentinel and required same-filesystem
hardlink/rename semantics at realization and again before mutation. Refuse absent,
wrong, overlapping or aliased bindings. Keep capacity-domain identity independent
from target ID; exports on one server do not prove independent physical capacity.
Exact adoption preserves bytes. Only a distinct explicit empty-owned initialization
operation can create identity; missing sentinel never supplies that authority.

## Alternatives and consequences

Privileged HTTP, widening the old administration helper, arbitrary mount commands,
local-directory fallback, automatic copy mode and NAS provisioning were rejected.
Bound admission and observations while retaining actual executor ownership until
stopped/fenced. A timeout does not kill blocked NFS I/O. Drain accepted work and
provider operations before disable/retire/unmount, retain evidence on error, and
never force/lazy-unmount beneath uncertain work. Outages remain target-local for
observations; one global archive mutation lock and execution slot remain.

Amends [141](decision-141.md) and [165](decision-165.md) only to introduce a
separate provider boundary, retaining their protected legacy profile requirements.
Contracts: [provider and trust](../storage-targets.md#provider-and-trust-boundary),
[storage requirements](../storage-requirements.md), [security](../security.md).
Pure request identity: [target contracts](../../src/hfcache/target_contract.py).

[Decision175](decision-175.md) specifies protected relative archive roots and
separate initialization permission while retaining the deterministic target mount
domain and all existing policy/spec digests at their defaults.

[Decision176](decision-176.md) specifies the separate sealed provider lane,
native global exclusion, reserved outcome capacity and stopped-custody seam.

## Parsing repeated kernel observations

Each observer reads its required kernel views at every observation. The parser
may reuse the frozen records from a successful parse when the complete bytes
and the native or rootless parsing mode agree. Retain at most four tables per
process, each at most 32 KiB and 128 rows. Larger tables follow the full parser.
The same mount path can change mounts, flags or propagation between two reads.
Every caller still establishes its original namespace, filesystem and owner
and compares the records required at that point.
