# Add storage authority beside the legacy target projection

Protected optional archive-root resolution is amended by
[decision175](decision-175.md), preserving existing canonical policy/spec digests.
Provider admission, ownership and outcome sidecars are specified by
[decision176](decision-176.md), without rewriting the accepted migration chain.
The enrolled execution profile is specified by [decision 183](decision-183.md).

- Decision identity: 173.
- Status: Accepted design; activation requires matching implementation and checks.
- Date: 2026-11-14.

## Context

The first four SQL migrations define derived targets, placements and evidence.
Whole-authority backup comparison deliberately excludes those projection tables.
The old targets.enabled constraint also encodes original-only compatibility.
Turning that table alone into editable storage authority would hide product state
from authority proofs and confuse old single-target readers.

## Decision and rationale

Append normalized storage authority tables for stable identities, immutable specs,
versioned lifecycle/name/default/placement intent, trusted observations and admitted
job target scope. Keep existing target/evidence rows as compatibility projections;
new authoritative rows and references participate in complete backup/restore proofs.
Adopt the original target with its exact UUID and validated bootstrap root. If its
client binding is unknown, retain a distinct unbound adoption anchor and unknown
health. Never fabricate an NFS binding or Ready/writable permission. Fully bound
execution snapshots remain separate from this honest migration provenance.

Desired placement commits with its immutable Library version, independently of
actual publication evidence. Legacy bodies cannot reset or export away a
nonoriginal destination. Existing-key observation precedes fresh placement checks.
New job target/spec scope must be part of atomic admission/seal/coalescing identity;
historical intent JSON and digests are never rewritten. New nonoriginal execution
requires a versioned target-aware job contract, not a default-labelled old intent.

The negotiated job format uses schema 2 and `jobs-v2`. SQL migration 19
preserves earlier intent bytes and keys. For new negotiated work, its seal
joins exact Library versions and the destination or explicit Verify scope
to the immutable target spec. Private worker messages retain the original
controller binding and additionally authenticate the admitted target scope.
A role capable of checking the target in its own mount namespace must be
available for fresh admissions. Accepted keys and saved results can be read
from SQLite when that role or the target is offline.

## Alternatives and consequences

Rewriting accepted migrations, using only the derived targets table, inventing a
binding from a pathname, widening old strict DTOs and appending target snapshots
after acknowledgement were rejected. Separate authority/projection rows add explicit
joins and consistency checks, but preserve backup boundaries and old identities.
There is one SQL owner and no new execution lane. Saving registration/placement
never performs storage effects; actual observation does not grant write authority.

For metadata disable, native pending-work guards rely on the existing joined
command/outcome proof: terminal attempts require the immutable original operation
stop and result relationship. A still-running idle worker is not an active command;
uncertain or blocked attempts remain references that prohibit disable. This does
not qualify a host unmount or treat a timeout as stopped I/O. Provider unmount
requires its separate fresh effecting-cohort/interlock proof.

Storage adoption supports the predecessor's exact original legacy target only.
Additional legacy IDs stop migration without rewriting their rows or evidence;
they may refer to historical physical copies and require explicit reconciliation.
Normal unselected generations of the original target remain preserved history.

Amends [171](decision-171.md), retaining [168](decision-168.md)'s atomic intent and
[167](decision-167.md)'s projection guarantees. Contracts: [Storage targets](../storage-targets.md),
[configuration](../configuration.md), [private formats](../schemas.md).
